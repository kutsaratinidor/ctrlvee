import asyncio
import io
import logging
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta, time as dtime
from typing import Optional
from urllib.parse import unquote

import discord
from discord.ext import commands, tasks

from ..config import Config
from ..utils.media_utils import MediaUtils
from ..utils.sticky_tracks import season_folder, sure_episode
from ..services.stats_service import POSTER_RETRY_SECONDS
from .scheduler import PH_TZ, _title_key

logger = logging.getLogger(__name__)

# ponytail: a 30s tick against 60s buckets misses minutes above 2x speed, so a title
# played faster can't reach "finished"; mark the whole span between ticks if that matters.
TICK_SECONDS = 30


def _anime_episode(raw: str) -> tuple | None:
    """(show, season or None, episode, year) for a file numbered like "Show 2 - 22", which
    parse_tv_filename doesn't read; None for anything else."""
    found = None if MediaUtils.parse_tv_filename(raw)[2] else sure_episode(raw, raw)
    if not found:
        return None
    show, season, episode, year = found
    folder = season_folder(raw)
    return show, folder[1] if season is None and folder else season, episode, year


def stats_title_key(item) -> str | None:
    """Stable key for a playlist item. The filename's title and year survive Radarr
    upgrades, and SxxEyy stays in the parsed title, so episodes count separately."""
    if item is None:
        return None
    raw = item.get('uri') or item.get('name')
    key = _title_key(raw)
    if not key:
        return None
    title, year = key
    anime = _anime_episode(unquote(raw))
    if anime:
        show, season, episode, year = anime
        return f"{' '.join(re.findall(r'[^\W_]+', show.lower()))} s{season or 0:02d}e{episode:02d}|{year or ''}"
    _, season, episode, _ = MediaUtils.parse_tv_filename(unquote(raw))
    if episode and not MediaUtils.parse_tv_filename(title)[2]:
        # "Show (2024) - S02E03": the movie title stops at the year, before the episode
        title = f"{title} s{season or 0:02d}e{episode:02d}"
    return f"{title}|{year or ''}"


def _set_aside_merged_shows(stats) -> None:
    """Until 1.40.1 every episode of a show with a year in its filename shared one ladder key that
    looked like a movie's. Stop counting the ones a known episode file shows to be a series."""
    entries = [*stats.titles["info"].items()]
    entries += [(e["key"], e) for e in [*stats.recent, *(h for titles in stats.history.values() for h in titles)]]
    films = {key for key, e in entries if e.get("uri") and not key.startswith("tv|")}
    merged = set()
    for key, entry in entries:
        old = _title_key(entry["uri"]) if key.startswith("tv|") and entry.get("uri") else None
        if old and not MediaUtils.parse_tv_filename(old[0])[2]:
            merged.add(f"{old[0]}|{old[1] or ''}")
    moved = stats.set_aside(merged - films)
    if moved:
        logger.info(f"Set aside {moved} old entries that counted a whole show as one movie")


def _refile_anime(stats) -> None:
    """Until 1.44.1 files numbered like "Show 2 - 22" counted as movies: move them to their show."""
    entries = [*stats.titles["info"].items()]
    entries += [(e["key"], e) for e in [*stats.recent, *(h for titles in stats.history.values() for h in titles)]]
    moves = {}
    for key, entry in entries:
        old = _title_key(entry["uri"]) if entry.get("uri") and not key.startswith("tv|") else None
        if not old or key != f"{old[0]}|{old[1] or ''}" or not _anime_episode(unquote(entry["uri"])):
            continue
        new, name, label = view_info(entry)
        # "frieren 05" was one episode, but "saiki kusuo no psi nan 2" was all of them together
        single = re.search(rf"\b0*{int(label.split('E')[1])}(v\d)?$", old[0])
        moves[key] = (new, name, label, stats_title_key(entry) if single else None)
    if moves:
        stats.refile(moves)
        logger.info(f"Moved {len(moves)} anime entries that counted as movies to their shows")


def view_info(item):
    """(key, name, episode label) for the recently viewed list. Episodes of one show
    and season share an entry, so a binge doesn't push everything else off the list."""
    raw = unquote(item.get('uri') or item.get('name') or '')
    tv_title, season, episode, _ = MediaUtils.parse_tv_filename(raw)
    if tv_title and episode:
        return f"tv|{tv_title.lower()}|{season}", tv_title, f"S{int(season or 0):02d}E{int(episode):02d}"
    anime = _anime_episode(raw)
    if anime:
        show, season, episode, _ = anime
        label = f"E{episode:02d}" if season is None else f"S{season:02d}E{episode:02d}"
        return f"tv|{show.lower()}|{season}", show, label
    title, year = MediaUtils.parse_movie_filename(raw)
    return stats_title_key(item), f"{title} ({year})" if year else (title or raw), None


def tmdb_card(tmdb, item) -> dict:
    """Title, link and poster from TMDB for a playlist leaf or a recent entry (both have
    uri/name); {"poster": None} when nothing matched."""
    raw = unquote(item.get('uri') or item.get('name') or '')
    embed, _ = tmdb.lookup_media_embed(raw, item.get('uri'))
    if not embed:
        return {"poster": None}
    return {"title": embed.title, "url": embed.url, "poster": embed.thumbnail.url}


def _format_ladder(rows: list, value) -> str:
    return "\n".join(
        f"{rank}. {discord.utils.escape_markdown(name)} — {value(amount)}"
        for rank, (name, amount) in enumerate(rows, 1)
    )


def build_stats_embed(stats) -> discord.Embed:
    hours, finished = stats.ladders()
    embed = discord.Embed(title="🏆 Watch Leaderboard", color=discord.Color.gold())
    if not hours:
        embed.description = "No watch time recorded yet."
        return embed
    embed.add_field(name="Hours watched", value=_format_ladder(hours, lambda s: f"{s / 3600:.1f} h"), inline=False)
    embed.add_field(
        name="Titles finished",
        value=_format_ladder(finished, str) or "Nobody has finished a title yet.",
        inline=False,
    )
    return embed


# Fallback when the grid image can't be made: Discord merges up to 4 embeds that share a
# url into one card with an image grid. That's client behaviour, not documented API.
GALLERY_URL = "https://www.themoviedb.org/"
GALLERY_SIZE = 4
GRID_FILENAME = "recently-watched.jpg"

# Last rendered grid: (tiles, jpeg). /stats reuses it until the list or a poster changes.
_grid_cache: list = [None, None]


def _recent_line(rank: int, entry: dict) -> str:
    title = discord.utils.escape_markdown(entry.get("title") or entry["name"])
    if entry.get("url"):
        title = f"[{title}]({entry['url']})"
    episode = f" · {entry['episode']}" if entry.get("episode") else ""
    return f"**{rank}.** {title}{episode}"


def grid_cells() -> int:
    """Titles in the Recently Watched card: STATS_POSTER_GRID_MAX squared."""
    return Config.STATS_POSTER_GRID_MAX ** 2


def _render_grid(tiles: tuple) -> bytes:
    if _grid_cache[0] == tiles:
        return _grid_cache[1]
    from ..utils import poster_grid  # Pillow; if it's missing, /stats falls back to the gallery
    jpeg, complete = poster_grid.render(list(tiles))
    # Keep a grid with a failed download only for this reply, so the next /stats tries again
    _grid_cache[:] = [tiles, jpeg] if complete else [None, None]
    return jpeg


async def build_stats_message(stats) -> dict:
    """Keyword arguments for send(): the leaderboard, then one "Recently Watched" card with
    the titles over a poster grid image. Who watched and for how long is the leaderboard's job."""
    board = build_stats_embed(stats)
    recent = stats.recently_viewed(limit=grid_cells())
    if not recent:
        return {"embeds": [board]}
    card = discord.Embed(
        title="🎬 Recently Watched",
        url=GALLERY_URL,
        description="\n".join(_recent_line(rank, e) for rank, e in enumerate(recent, 1)),
        color=discord.Color.blurple(),
    )
    if not any(e.get("poster") for e in recent):
        return {"embeds": [board, card]}
    tiles = tuple((e.get("title") or e["name"], e.get("poster")) for e in recent)
    try:
        jpeg = await asyncio.to_thread(_render_grid, tiles)
    except Exception:
        logger.exception("Poster grid failed; using Discord's 4-poster gallery instead")
        posters = [e["poster"] for e in recent[:GALLERY_SIZE] if e.get("poster")]
        card.set_image(url=posters[0])
        return {"embeds": [board, card] + [discord.Embed(url=GALLERY_URL).set_image(url=p) for p in posters[1:]]}
    card.set_image(url=f"attachment://{GRID_FILENAME}")
    return {"embeds": [board, card], "file": discord.File(io.BytesIO(jpeg), filename=GRID_FILENAME)}


HISTORY_PAGE = 10
WATCHED_MAX = 16  # /watched grid: up to 4x4
WATCHED_FILENAME = "watched.jpg"
WRAPPED_FILENAME = "wrapped.jpg"
POSTER_FILENAME = "wrapped.png"
TV_POSTER_FILENAME = "wrapped-tv.png"


def _history_line(rank: int, entry: dict) -> str:
    hours = f" — {entry['seconds'] / 3600:.1f} h" if entry["seconds"] else ""
    when = f" · <t:{entry['last']}:d>" if entry.get("last") else ""
    return f"{_recent_line(rank, entry)}{hours}{when}{' ✅' if entry.get('finished') else ''}"


def history_embed(name: str, entries: list, page: int) -> discord.Embed:
    pages = max(1, -(-len(entries) // HISTORY_PAGE))
    start = page * HISTORY_PAGE
    embed = discord.Embed(
        title=f"📜 {discord.utils.escape_markdown(name)}'s Watch History",
        description="\n".join(
            _history_line(rank, e) for rank, e in enumerate(entries[start:start + HISTORY_PAGE], start + 1)
        ) or "Nothing watched yet.",
        color=discord.Color.blurple(),
    )
    if entries:
        embed.set_footer(text=f"Page {page + 1}/{pages} · {len(entries)} titles · ✅ finished")
    return embed


class HistoryView(discord.ui.View):
    """Prev/next buttons over a history."""

    def __init__(self, name: str, entries: list):
        super().__init__(timeout=300)
        self.name, self.entries, self.page = name, entries, 0
        self.pages = max(1, -(-len(entries) // HISTORY_PAGE))
        self._sync()

    def _sync(self):
        self.prev.disabled = self.page == 0
        self.next.disabled = self.page >= self.pages - 1

    async def _show(self, interaction: discord.Interaction, step: int):
        self.page = min(max(self.page + step, 0), self.pages - 1)
        self._sync()
        await interaction.response.edit_message(embed=history_embed(self.name, self.entries, self.page), view=self)

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._show(interaction, -1)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._show(interaction, 1)


def _display_name(user) -> str:
    return getattr(user, "display_name", None) or str(user)


def build_history_message(stats, user) -> dict:
    """Keyword arguments for send(): `user`'s whole history, newest first, 10 a page."""
    entries = stats.user_history(user.id)
    message = {"embed": history_embed(_display_name(user), entries, 0)}
    if len(entries) > HISTORY_PAGE:
        message["view"] = HistoryView(_display_name(user), entries)
    return message


async def _fill_history_posters(stats, user_ids: list, entries: list, tmdb) -> None:
    """Look up missing posters for history `entries` on TMDB, and keep them in these people's histories."""
    now = int(time.time())
    missing = [
        e for e in entries if not e.get("poster") and now - e.get("poster_checked", 0) >= POSTER_RETRY_SECONDS
    ] if tmdb else []

    async def look_up(entry):
        # A line rebuilt from the ladder file has no uri; its episode tells TMDB it's a show
        item = entry if entry.get("uri") or not entry.get("episode") else {"name": f"{entry['name']} {entry['episode']}"}
        try:
            return await asyncio.to_thread(tmdb_card, tmdb, item)
        except Exception:
            logger.exception("Poster lookup failed")
            return {"poster": None}

    for entry, found in zip(missing, await asyncio.gather(*map(look_up, missing))):
        found = {**found, "poster_checked": now}
        entry.update(found)
        for user_id in user_ids:
            stats.set_history_poster(user_id, entry["key"], found)
    if missing:
        stats.save()


async def _with_grid(card: discord.Embed, entries: list, filename: str) -> dict:
    """Keyword arguments for send(): `card` over a poster grid of `entries`, or alone without posters."""
    if not any(e.get("poster") for e in entries):
        return {"embed": card}
    try:
        from ..utils import poster_grid
        jpeg, _ = await asyncio.to_thread(poster_grid.render, [(e.get("title") or e["name"], e.get("poster")) for e in entries])
    except Exception:
        logger.exception("Poster grid failed; sending the card without it")
        return {"embed": card}
    card.set_image(url=f"attachment://{filename}")
    return {"embed": card, "file": discord.File(io.BytesIO(jpeg), filename=filename)}


async def build_watched_message(stats, user, tmdb=None) -> dict:
    """Keyword arguments for send(): `user`'s latest WATCHED_MAX titles over a poster grid,
    like the /stats Recently Watched card. Missing posters are looked up on TMDB first."""
    recent = stats.user_history(user.id)[:WATCHED_MAX]
    await _fill_history_posters(stats, [user.id], recent, tmdb)
    card = discord.Embed(
        title=f"🎬 Recently Watched by {discord.utils.escape_markdown(_display_name(user))}",
        description="\n".join(_recent_line(rank, e) for rank, e in enumerate(recent, 1)) or "Nothing watched yet.",
        color=discord.Color.blurple(),
    )
    return await _with_grid(card, recent, WATCHED_FILENAME)


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _persona(data: dict) -> tuple:
    """(emoji, name, line) for someone's watching style, all playful; the first that fits wins."""
    titles = data["finished"] + data["unfinished"]
    decade = data["decades"].most_common(1)
    if titles < 3:
        return "🌱", "The Newcomer", "just getting started"
    if data["episodes"] > len(data["movies"]):
        return "📺", "The Binge-Watcher", "just one more episode"
    if data["finished"] >= titles * 0.7:
        return "🏁", "The Finisher", "stays until the credits"
    if data["unfinished"] >= titles * 0.7:
        return "🦋", "The Sampler", "a bit of everything, the end of very little"
    if decade and decade[0][0] < 2000:
        return "🕰️", "The Time Traveler", "they don't make them like they used to"
    return "🍿", "The Regular", "always up for a movie"


PERIOD_CHOICES = ("This month", "Last month", "This year", "Last year", "All time")
PERIOD_ERROR = "I don't know that period. Use `this month`, `last month`, `this year`, `last year`, `all time`, a year like `2026` or a month like `2026-12`."


def parse_period(text: str | None) -> str:
    """"" (all time), "YYYY" or "YYYY-MM" from what someone typed, in Philippines time.
    Raises ValueError when it's none of those."""
    text = " ".join((text or "").lower().split())
    today = datetime.now(PH_TZ).date()
    named = {
        "": "", "all": "", "all time": "",
        "month": f"{today:%Y-%m}", "this month": f"{today:%Y-%m}",
        "last month": f"{today.replace(day=1) - timedelta(days=1):%Y-%m}",
        "year": f"{today.year}", "this year": f"{today.year}", "last year": f"{today.year - 1}",
    }
    if text in named:
        return named[text]
    if len(text) == 4:
        return f"{datetime.strptime(text, '%Y'):%Y}"
    return f"{datetime.strptime(text, '%Y-%m'):%Y-%m}"


def period_label(period: str) -> str:
    return f"{datetime.strptime(period, '%Y-%m'):%B %Y}" if len(period) == 7 else period


def _wrapped_card(name: str, period: str) -> discord.Embed:
    """The recap card, saying nothing was watched until it's filled in."""
    label = period_label(period)
    return discord.Embed(
        title=f"🎁 {discord.utils.escape_markdown(name)}'s CtrlVee Wrapped" + (f" · {label}" if label else ""),
        description=f"Nothing recorded for {label}." if label else "Nothing watched yet.",
        color=discord.Color.fuchsia(),
    )


def _top_lines(data: dict) -> str:
    """The most-watched movies and shows, each ranked under its own heading."""
    return "\n\n".join(
        f"**{heading}**\n" + "\n".join(
            f"{_season_line(rank, e)} — {e['seconds'] / 3600:.1f} h" for rank, e in enumerate(top, 1)
        )
        for heading, top in (("🎬 Top movies", data["top_movies"]), ("📺 Top TV shows", data["top_shows"])) if top
    )


def _hour_label(hour: int) -> str:
    return f"{hour % 12 or 12} {'AM' if hour % 24 < 12 else 'PM'}"


def _add_recap_fields(card: discord.Embed, data: dict, genres, period: str) -> None:
    """The fields the personal and server recaps share."""
    movies = _count(len(data["movies"]), "movie")
    if period:
        titles = f"{movies}, {_count(data['shows'], 'show')}\n{data['finished']} finished"
    else:
        titles = f"{movies}, {_count(data['episodes'], 'episode')}\n{data['finished']} finished, {data['unfinished']} not yet"
    card.add_field(name="🎬 Titles", value=titles)
    tally = Counter(g for key in sorted(data["movies"]) for g in genres.genres_for_key(key)) if genres else None
    if tally:
        card.add_field(name="🎭 Top genres", value="\n".join(f"{g} ({n})" for g, n in tally.most_common(3)))
    if data["decades"]:
        decade, n = data["decades"].most_common(1)[0]
        card.add_field(name="📅 Favorite decade", value=f"{decade}s ({_count(n, 'title')})")
    if data["hours"]:
        hour = data["hours"].most_common(1)[0][0]
        card.add_field(name="🌙 Peak hour", value=f"{_hour_label(hour)} to {_hour_label(hour + 1)} (PH time)")
    if data["days"]:
        day, seconds = data["days"].most_common(1)[0]
        card.add_field(name="🔥 Biggest day", value=f"{date.fromisoformat(day):%a, %b %d, %Y}\n{seconds / 3600:.1f} h")
        if data["streak"] > 1:
            card.add_field(name="📆 Longest streak", value=f"{data['streak']} days in a row")
    # Hours and days were recorded later than the rest, so say from when
    since = f"{date.fromisoformat(data['since']):%b %d, %Y}" if data["since"] else None
    footer = period_label(period) if period else "All-time, since tracking began"
    if period and since and data["since"][:len(period)] == period:
        footer += f" · recorded since {since}"
    elif not period and since:
        footer += f" · hours and days since {since}"
    card.set_footer(text=footer)


def _strip_name(entry: dict, printable) -> str:
    season = (entry.get("episode") or "").split("E")[0]
    return f"{printable(entry.get('title'), printable(entry['name'], 'Untitled'))} {season}".strip()


def _season_line(rank: int, entry: dict) -> str:
    # A show's line is a whole season, so label it S02 rather than its latest episode
    return _recent_line(rank, {**entry, "episode": (entry.get("episode") or "").split("E")[0]})


async def _draw_poster(filename: str, period: str, lead: str, title: str, tagline: str, credits: list,
                       extras: list, heading: str, entries: list, hours: dict | None = None) -> discord.File:
    """A recap poster as an attachment, with its text for screen readers. Raises when it can't be drawn."""
    from ..utils import wrapped_poster as wp
    top = [(_strip_name(e, wp.printable), e["seconds"], e.get("poster")) for e in entries]
    footer = f"CtrlVee Wrapped, {period_label(period) or 'all time'}"
    image = await asyncio.to_thread(wp.render, lead, title, tagline, credits, extras, footer, heading, top, hours)
    alt = f"{lead} {title}. {tagline} " + " ".join(f"{a}: {b}{', ' + c if c else ''}." for a, b, c in credits)
    return discord.File(io.BytesIO(image), filename=filename, description=" ".join(alt.split())[:1000])


def _tv_poster(data: dict, period: str, name: str, fan: tuple | None):
    """Coroutine drawing the "On TV" poster of the top shows."""
    from ..utils.wrapped_poster import hours_text, printable
    best = data["top_shows"][0]
    season = (best.get("episode") or "").split("E")[0]
    credits = [
        ("Running time", f"{hours_text(data['tv_seconds'])} hours", f"{_count(data['seasons'], 'season')} of {_count(data['shows'], 'show')}"),
        ("Most watched", _strip_name({**best, "episode": None}, printable), f"{season + ', ' if season else ''}{hours_text(best['seconds'])} hours"),
    ]
    if fan:
        credits.append(fan)
    return _draw_poster(
        TV_POSTER_FILENAME, period, f"{name} in {period_label(period)}" if period else name, "On TV", "",
        credits, [], "TV shows", data["top_shows"],
    )


async def _with_posters(card: discord.Embed, data: dict, genres, period: str, name: str, lead: str, title: str,
                        tagline: str, detail: str, partner: tuple | None, tv_fan: tuple | None) -> dict:
    """Keyword arguments for send(): the recap as a movie poster and, for someone who watched
    both, another one for TV shows; each in a card with links to its titles. Falls back to `card`
    over the plain poster grid when the first can't be drawn. `name` is who the TV poster is about."""
    # Someone who only watched TV gets their shows on the first poster, and no second one
    movies, shows = data["top_movies"], data["top_shows"]
    both = bool(movies and shows)
    try:
        from ..utils import wrapped_poster as wp
        counts = [(len(data["movies"]), "movie")]
        if not both:
            counts.append((data["shows"], "show") if period else (data["episodes"], "episode"))
        seen = [_count(n, noun) for n, noun in counts if n]
        tally = Counter(g for key in sorted(data["movies"]) for g in genres.genres_for_key(key)) if genres else Counter()
        kinds = [g for g, _ in tally.most_common(3)]
        # Running time and up to two more; what isn't a credit goes on the line below them
        credits = [("Running time", f"{wp.hours_text(data['seconds'])} hours", detail)]
        if data["hours"]:
            credits.append(("Showtime", _hour_label(max(data["hours"], key=data["hours"].get)), None))
        elif kinds:
            credits.append(("Genre", kinds[0], ", ".join(kinds[1:])))
            kinds = []
        if partner:
            credits.append(partner)
        extras = []
        if seen and len(credits) < 3:
            credits.append(("Titles", seen[0], "".join(seen[1:])))
        elif seen:
            extras.append(f"{', '.join(seen)}.")
        if kinds:
            extras.insert(0, f"{', '.join(kinds)}.")
        if data["streak"] > 1:
            extras.append(f"Longest streak: {data['streak']} days.")
        drawings = [_draw_poster(
            POSTER_FILENAME, period, lead, title, tagline, credits, extras,
            "Movies" if movies else "TV shows", movies or shows, data["hours"],
        )]
        if both:
            drawings.append(_tv_poster(data, period, name, tv_fan))
        files = await asyncio.gather(*drawings, return_exceptions=True)
        if isinstance(files[0], BaseException):
            raise files[0]
    except Exception:
        logger.exception("Wrapped poster failed; sending the card instead")
        return await _with_grid(card, movies + shows, WRAPPED_FILENAME)
    links = discord.Embed(
        title=card.title, color=card.color, description=_top_lines({**data, "top_shows": [] if both else shows}),
    ).set_footer(text=card.footer.text).set_image(url=f"attachment://{POSTER_FILENAME}")
    if not both:
        return {"embeds": [links], "files": files}
    tv = discord.Embed(color=discord.Color.dark_purple(), description=_top_lines({**data, "top_movies": []}))
    if isinstance(files[1], BaseException):
        # The list of shows still goes out, just without its poster
        logger.error("TV poster failed; sending its list without it", exc_info=files.pop())
    else:
        tv.set_image(url=f"attachment://{TV_POSTER_FILENAME}")
    return {"embeds": [links, tv], "files": files}


async def build_wrapped_message(stats, user, tmdb=None, genres=None, period: str = "") -> dict:
    """Keyword arguments for send(): `user`'s recap over posters of their top titles, all-time
    or for a period from parse_period()."""
    data = stats.wrapped(user.id, period)
    card = _wrapped_card(_display_name(user), period)
    if data is None:
        return {"embed": card}
    await _fill_history_posters(stats, [user.id], data["top_movies"] + data["top_shows"], tmdb)
    # The watching style needs unfinished titles, which have no dates
    emoji, style, line = ("", "", "") if period else _persona(data)
    card.description = ("" if period else f"{emoji} **{style}**: {line}\n\n") + _top_lines(data)
    card.add_field(name="⏱️ Watch time", value=f"{data['seconds'] / 3600:.1f} h\n#{data['rank']} of {data['watchers']} in the room")
    if data["twin"]:
        name, n = data["twin"]
        card.add_field(name="👯 Watch twin", value=f"{discord.utils.escape_markdown(name)}\n{_count(n, 'title')} in common")
    if data["buddy"]:
        name, seconds = data["buddy"]
        card.add_field(name="🛋️ Couch buddy", value=f"{discord.utils.escape_markdown(name)}\n{seconds / 3600:.1f} h together")
    _add_recap_fields(card, data, genres, period)
    if not any(e.get("poster") for e in data["top_movies"] + data["top_shows"]):
        return {"embed": card}
    from ..utils.wrapped_poster import hours_text, printable
    # A name the fonts can't draw gives way to the plain-letters Discord username
    name = printable(_display_name(user), printable(getattr(user, "name", ""), "Our star"))
    partner = None
    if data["buddy"]:
        partner = ("Co-starring", printable(data["buddy"][0], "A mystery guest"), f"{hours_text(data['buddy'][1])} hours on the same couch")
    elif data["twin"]:
        partner = ("Also seen by", printable(data["twin"][0], "A mystery guest"), f"{_count(data['twin'][1], 'title')} in common")
    tv_fan = None
    if data["tv_twin"]:
        tv_fan = ("Also watching", printable(data["tv_twin"][0], "A mystery guest"), f"{_count(data['tv_twin'][1], 'season')} in common")
    return await _with_posters(
        card, data, genres, period, name=name, tv_fan=tv_fan,
        lead=f"{name} in" if period else f"{name} is",
        title=period_label(period) if period else style,
        tagline="" if period else f"{line[0].upper()}{line[1:]}.",
        detail=f"#{data['rank']} of {data['watchers']} in the room", partner=partner,
    )


async def build_server_wrapped_message(stats, server_name: str, tmdb=None, genres=None, period: str = "") -> dict:
    """Keyword arguments for send(): everyone's recap together, over posters of the top titles,
    all-time or for a period from parse_period()."""
    data = stats.server_wrapped(period)
    card = _wrapped_card(server_name, period)
    if data is None:
        return {"embed": card}
    await _fill_history_posters(stats, data["user_ids"], data["top_movies"] + data["top_shows"], tmdb)
    card.description = (
        f"**{data['seconds'] / 3600:.1f} h** watched by {'1 person' if data['watchers'] == 1 else str(data['watchers']) + ' people'}, "
        "everyone's time added up\n\n" + _top_lines(data)
    )
    card.add_field(name="🏆 Top watchers", value=_format_ladder(data["leaders"], lambda s: f"{s / 3600:.1f} h"))
    if data["duo"]:
        a, b, n = data["duo"]
        card.add_field(
            name="👯 Closest duo",
            value=f"{discord.utils.escape_markdown(a)} & {discord.utils.escape_markdown(b)}\n{_count(n, 'title')} in common",
        )
    if data["buddies"]:
        a, b, seconds = data["buddies"]
        card.add_field(
            name="🛋️ Couch buddies",
            value=f"{discord.utils.escape_markdown(a)} & {discord.utils.escape_markdown(b)}\n{seconds / 3600:.1f} h together",
        )
    _add_recap_fields(card, data, genres, period)
    if not any(e.get("poster") for e in data["top_movies"] + data["top_shows"]):
        return {"embed": card}
    from ..utils.wrapped_poster import hours_text, printable
    name = printable(server_name, "The movie room")
    partner = None
    if data["buddies"] or data["duo"]:
        a, b, n = data["buddies"] or data["duo"]
        together = f"{hours_text(n)} hours together" if data["buddies"] else f"{_count(n, 'title')} in common"
        partner = ("Co-starring", printable(a, "A mystery guest"), f"and {printable(b, 'a mystery guest')}, {together}")
    tv_fan = None
    if data["tv_fan"]:
        tv_fan = ("Biggest fan", printable(data["tv_fan"][0], "A mystery guest"), f"{hours_text(data['tv_fan'][1])} hours of TV")
    message = await _with_posters(
        card, data, genres, period, name=name, tv_fan=tv_fan,
        lead=f"{name} in" if period else "Everyone in",
        title=period_label(period) if period else name,
        tagline="", detail=f"between {'1 person' if data['watchers'] == 1 else str(data['watchers']) + ' people'}",
        partner=partner,
    )
    if "embeds" in message:  # The poster has no room for the ranking
        message["embeds"][0].add_field(name=card.fields[0].name, value=card.fields[0].value)
    return message


def announce_time() -> dtime | None:
    """STATS_ANNOUNCE_TIME as a Philippines-time time of day, or None when it's off or invalid."""
    raw = Config.STATS_ANNOUNCE_TIME
    if raw.lower() in {"", "off", "0", "false", "no"}:
        return None
    try:
        return datetime.strptime(raw, "%H:%M").time().replace(tzinfo=PH_TZ)
    except ValueError:
        logger.warning(f"STATS_ANNOUNCE_TIME={raw!r} isn't HH:MM; the daily stats post is off")
        return None


def _announce_text() -> str:
    command = "`/stats`" if Config.ENABLE_SLASH_COMMANDS else f"`{Config.DISCORD_COMMAND_PREFIX}stats`"
    return f"📊 **Daily watch stats** · run {command} anytime to see the latest"


def _year_end_text(period: str) -> str:
    command = "`/wrapped`" if Config.ENABLE_SLASH_COMMANDS else f"`{Config.DISCORD_COMMAND_PREFIX}wrapped`"
    watched = f"what we watched in {period}" if period else "everything we've watched so far"
    return f"🎆 **Happy New Year!** Here's {watched} · run {command} for your own recap"


class StatsCommands(commands.Cog):
    """Tracks who is in the voice room during playback and shows the leaderboard."""

    def __init__(self, bot: commands.Bot, vlc, stats, tmdb=None, genres=None):
        self.bot = bot
        self.vlc = vlc
        self.stats = stats
        if stats is not None:
            _refile_anime(stats)
            _set_aside_merged_shows(stats)  # also drops the ladder keys that stood for a whole anime season
        self.tmdb = tmdb
        self.genres = genres
        self._empty_since = None  # monotonic time the room last went watcher-free

    async def cog_load(self):
        self._track.start()
        when = announce_time()
        if when:
            # A fixed time of day rather than an interval, so restarts don't move it
            self._announce.change_interval(time=when)
            self._announce.start()
            logger.info(f"Daily stats post at {when.strftime('%H:%M')} PH time")

    async def cog_unload(self):
        self._track.cancel()
        self._announce.cancel()

    @tasks.loop(hours=24)  # replaced by the configured time of day in cog_load
    async def _announce(self):
        """Post the leaderboard to the watch announce channels, once there's anything on it.
        On December 31 the server's recap of the year follows it."""
        if not self.stats.ladders()[0]:
            return
        today = datetime.now(PH_TZ)
        # 2026 has dates for its last week only, so that year's post covers all time
        period = str(today.year) if today.year >= 2027 else ""
        year_end = (today.month, today.day) == (12, 31) and self.stats.server_wrapped(period) is not None
        for channel_id in Config.get_announce_channel_ids():
            try:
                channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
                # Built per channel: an attached file can only be sent once (the grid image is cached)
                await channel.send(content=_announce_text(), **await build_stats_message(self.stats))
                logger.info(f"Posted daily stats to channel {channel_id}")
                if year_end:
                    await channel.send(content=_year_end_text(period), **await build_server_wrapped_message(
                        self.stats, channel.guild.name, self.tmdb, self.genres, period
                    ))
                    logger.info(f"Posted the year-end recap to channel {channel_id}")
            except Exception:
                # One bad channel mustn't stop the others, or end the loop
                logger.exception(f"Daily stats post to channel {channel_id} failed")

    @_announce.before_loop
    async def _before_announce(self):
        await self.bot.wait_until_ready()

    @tasks.loop(seconds=TICK_SECONDS)
    async def _track(self):
        try:
            channel = self.bot.get_channel(Config.VOICE_JOIN_CHANNEL_ID)
            if not isinstance(channel, discord.VoiceChannel):
                return
            await self._idle_shuffle(channel)
            viewers = {m.id: m.display_name for m in channel.members if not m.bot}
            if not viewers:
                return
            status = await asyncio.to_thread(self.vlc.get_status)
            if status is None or status.findtext('state') != 'playing':
                return
            playlist = await asyncio.to_thread(self.vlc.get_playlist)
            leaves = playlist.findall('.//leaf') if playlist is not None else []
            item = next((leaf for leaf in leaves if leaf.get('current')), None)
            now = datetime.now(PH_TZ)
            self.stats.record(
                viewers,
                stats_title_key(item),
                int(status.findtext('time') or 0),
                int(status.findtext('length') or 0),
                TICK_SECONDS,
                now,
            )
            if item is not None:
                entry = self.stats.record_view(*view_info(item), viewers, TICK_SECONDS, now)
                if entry:
                    entry["uri"] = item.get('uri')  # so a later poster retry can look it up
            if self.tmdb:
                await self._fill_poster()
            self.stats.save()
        except Exception:
            # An unhandled error would stop the loop for the rest of the session
            logger.exception("Watch stats tick failed")

    async def _idle_shuffle(self, channel):
        """Turn shuffle back on once nobody but bots and the streaming account has been in
        the room for IDLE_SHUFFLE_MINUTES, e.g. after a series binge left it off."""
        if Config.IDLE_SHUFFLE_MINUTES <= 0:
            return
        if any(not m.bot and m.id not in Config.STATS_EXCLUDED_USER_IDS for m in channel.members):
            self._empty_since = None
            return
        now = time.monotonic()
        if self._empty_since is None:
            self._empty_since = now
        if now - self._empty_since < Config.IDLE_SHUFFLE_MINUTES * 60:
            return
        if self.vlc._queued_items:  # soft queue turned shuffle off and restores it itself
            return
        self._empty_since = now  # check again after another idle stretch, not every tick
        status = await asyncio.to_thread(self.vlc.get_status)
        if status is None or status.findtext('random') == 'true':
            return
        if await asyncio.to_thread(self.vlc.toggle_shuffle) is None:
            return
        logger.info("Voice room idle; shuffle turned back on")
        for channel_id in (Config.COMMAND_CHANNEL_IDS or Config.get_announce_channel_ids())[:1]:
            target = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            await target.send("💤 No one's watching the stream, so shuffle is back on.")

    async def _fill_poster(self):
        """At most one TMDB lookup a tick, for the first title in the grid still missing its poster."""
        now = time.time()
        entry = self.stats.poster_due(grid_cells(), now)
        if entry is None:
            return
        entry["poster_checked"] = int(now)
        try:
            entry.update(await asyncio.to_thread(tmdb_card, self.tmdb, entry))
        except Exception:
            # Counts as an empty result and is retried later; it mustn't stop the save
            logger.exception("Poster lookup failed")
            entry.setdefault("poster", None)

    @_track.before_loop
    async def _before_track(self):
        await self.bot.wait_until_ready()
        if not isinstance(self.bot.get_channel(Config.VOICE_JOIN_CHANNEL_ID), discord.VoiceChannel):
            logger.warning("Watch stats inactive: VOICE_JOIN_CHANNEL_ID is not a voice channel the bot can see")

    @commands.command(name="stats", aliases=["leaderboard"])
    @commands.guild_only()
    async def stats_cmd(self, ctx: commands.Context):
        """Show the watch leaderboard."""
        async with ctx.typing():
            message = await build_stats_message(self.stats)
        await ctx.send(**message)

    @commands.command(name="history")
    @commands.guild_only()
    async def history_cmd(self, ctx: commands.Context, member: discord.Member = None):
        """List everything someone watched, newest first (default: you)."""
        await ctx.send(**build_history_message(self.stats, member or ctx.author))

    @commands.command(name="watched")
    @commands.guild_only()
    async def watched_cmd(self, ctx: commands.Context, member: discord.Member = None):
        """Show someone's latest titles over a poster grid (default: you)."""
        async with ctx.typing():
            message = await build_watched_message(self.stats, member or ctx.author, self.tmdb)
        await ctx.send(**message)

    @commands.command(name="wrapped")
    @commands.guild_only()
    async def wrapped_cmd(self, ctx: commands.Context, member: Optional[discord.Member] = None, *, period: str = ""):
        """Show someone's watch recap (default: you, all time)."""
        try:
            period = parse_period(period)
        except ValueError:
            # Also where a misspelled member name ends up
            await ctx.send(f"{PERIOD_ERROR} To pick a person, @mention them first.")
            return
        async with ctx.typing():
            message = await build_wrapped_message(self.stats, member or ctx.author, self.tmdb, self.genres, period)
        await ctx.send(**message)

    @commands.command(name="server_wrapped", aliases=["serverwrapped"])
    @commands.guild_only()
    async def server_wrapped_cmd(self, ctx: commands.Context, *, period: str = ""):
        """Show the whole server's watch recap (default: all time)."""
        try:
            period = parse_period(period)
        except ValueError:
            await ctx.send(PERIOD_ERROR)
            return
        async with ctx.typing():
            message = await build_server_wrapped_message(self.stats, ctx.guild.name, self.tmdb, self.genres, period)
        await ctx.send(**message)
