"""The /schedule add form: find a title by name, then pick day and time (and episodes) from dropdowns.

Discord has no date picker, and a dropdown holds 25 options, a modal 5 fields.
"""
import asyncio
import hashlib
import logging
import re
import time
from datetime import datetime, timedelta

import discord

from ..utils.media_utils import MediaUtils
from ..utils.sticky_tracks import parse_episode, show_key
from .scheduler import PH_TZ, fill_durations, find_clashes, schedule_card, tmdb_info, total_seconds

logger = logging.getLogger(__name__)

MAX_OPTIONS = 25
TITLES_CACHE_SECONDS = 60  # Autocomplete asks on every keystroke
UNDO_SECONDS = 600  # Discord lets the bot edit its reply for 15 minutes


def episode_label(season: int | None, episode: int) -> str:
    return f"S{season:02d}E{episode:02d}" if season is not None else f"E{episode:02d}"


def build_titles(leaves: list) -> list:
    """One entry per movie and per series in the playlist, by name: {"id", "label", "name", "items"},
    where items are playlist leaves with their label, a series' in episode order."""
    parsed = []
    for number, leaf in enumerate(leaves, 1):
        raw = leaf.get("uri") or leaf.get("name") or ""
        parsed.append((number, leaf, raw, parse_episode(raw)))
    years = {}
    for _, _, raw, found in parsed:
        if found and found[3]:
            years.setdefault(show_key(raw), set()).add(found[3])

    titles = {}
    for number, leaf, raw, found in parsed:
        if found:
            name, season, episode, year = found
            key = show_key(raw)
            known = years.get(key, ())
            # Files of one show don't all carry its year; only keep same-named shows apart
            year = year or (next(iter(known)) if len(known) == 1 else None)
            entry = titles.setdefault(("tv", key, year), {"name": f"{name} ({year})" if year else name, "icon": "📺", "episodes": {}})
            entry["episodes"].setdefault((1 if season is None else season, episode), (episode_label(season, episode), leaf))
        else:
            name, year = MediaUtils.parse_movie_filename(raw)
            name = name or leaf.get("name") or "Unknown"
            titles[("movie", raw)] = {"name": f"{name} ({year})" if year else name, "icon": "🎬", "leaf": leaf, "number": number}

    names = [t["name"].lower() for t in titles.values()]
    result = []
    for key, t in titles.items():
        label = f"{t['icon']} {t['name']}"
        if "episodes" in t:
            items = [t["episodes"][n] for n in sorted(t["episodes"])]
            suffix = f" · {len(items)} episode{'' if len(items) == 1 else 's'}"
        else:
            items = [("", t["leaf"])]
            suffix = f" · #{t['number']}" if names.count(t["name"].lower()) > 1 else ""
        result.append({
            "id": "id:" + hashlib.md5(repr(key).encode()).hexdigest()[:16],
            "label": label[:100 - len(suffix)] + suffix, "name": t["name"], "series": "episodes" in t, "items": items,
        })
    return sorted(result, key=lambda t: t["name"].lower())


def search_titles(titles: list, typed: str) -> list:
    """Titles holding every typed word, those starting with the text first."""
    if typed.startswith("id:"):
        return [t for t in titles if t["id"] == typed]
    def norm(text):
        return " ".join(re.sub(r"\W+", " ", text.lower()).split())
    wanted = norm(typed)
    found = [t for t in titles if all(word in norm(t["name"]) for word in wanted.split())]
    return sorted(found, key=lambda t: not norm(t["name"]).startswith(wanted))


async def playlist_titles(cog) -> list | None:
    """build_titles() of the VLC playlist, cached briefly on the cog; None when VLC doesn't answer."""
    at, titles = getattr(cog, "_titles_cache", (0, None))
    if titles is None or time.monotonic() - at > TITLES_CACHE_SECONDS:
        def load():
            playlist = cog.vlc.get_playlist()
            return build_titles(playlist.findall(".//leaf")) if playlist is not None else None
        titles = await asyncio.to_thread(load)
        if titles is not None:
            cog._titles_cache = (time.monotonic(), titles)
    return titles


def _options(pairs, chosen) -> list:
    return [discord.SelectOption(label=label[:100], value=value, default=value == chosen) for value, label in pairs]


def day_choices(today) -> list:
    """(ISO date, label) for today and the days after it."""
    lead = {0: "Today, ", 1: "Tomorrow, "}
    days = ((n, today + timedelta(days=n)) for n in range(MAX_OPTIONS))
    return [(day.isoformat(), f"{lead.get(n, '')}{day:%a %b} {day.day}") for n, day in days]


def pick_episodes(items: list, start: str, count: int) -> list:
    """`count` items from the episode `start` names ("S02E14", "2x14" or "14"). ValueError when there's none."""
    m = re.fullmatch(r"(?i)\s*(?:s?(\d{1,2})\s*[ex]|e)?\s*(\d{1,4})\s*", start)
    if m:
        want = (int(m.group(1)) if m.group(1) else None, int(m.group(2)))
        for i, (label, _) in enumerate(items):
            season, episode = re.fullmatch(r"(?:S(\d+))?E(\d+)", label).groups()
            if int(episode) == want[1] and (want[0] is None or int(season or 1) == want[0]):
                return items[i:i + count]
    raise ValueError(f"I can't find episode `{start.strip()[:20]}`. The playlist has {items[0][0]} to {items[-1][0]}.")


class ScheduleForm(discord.ui.Modal):
    """Day and time in Philippines time, plus first episode and how many for a series."""

    def __init__(self, cog, title: dict, chosen: dict | None = None):
        super().__init__(title=f"Schedule: {title['name']}"[:45])
        self.cog, self.picked, chosen = cog, title, chosen or {}
        self.start = self.count = None
        if title["series"]:
            items = title["items"]
            if len(items) <= MAX_OPTIONS:
                self.start = discord.ui.Select(options=_options(((label, label) for label, _ in items), chosen.get("start", items[0][0])))
                self._field("Start from", self.start)
            else:
                self.start = discord.ui.TextInput(default=chosen.get("start"), placeholder=items[0][0], max_length=10)
                self._field("Start from", self.start, f"An episode from {items[0][0]} to {items[-1][0]}")
            counts = range(1, min(len(items), MAX_OPTIONS) + 1)
            self.count = discord.ui.Select(options=_options(
                ((str(n), "1 episode" if n == 1 else f"{n} in a row") for n in counts), chosen.get("count", "1")))
            self._field("Episodes", self.count)
        self.day = discord.ui.Select(placeholder="Pick a day", options=_options(day_choices(datetime.now(PH_TZ).date()), chosen.get("day")))
        self.hour = discord.ui.Select(placeholder="Pick an hour", options=_options(
            ((str(h), f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}") for h in range(24)), chosen.get("hour")))
        self.minute = discord.ui.Select(options=_options(((str(m), f":{m:02d}") for m in range(0, 60, 5)), chosen.get("minute", "0")))
        self._field("Day (Philippines time)", self.day)
        self._field("Hour", self.hour)
        self._field("Minute", self.minute)

    def _field(self, text: str, component, description: str | None = None) -> None:
        self.add_item(discord.ui.Label(text=text, description=description, component=component))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        chosen = {name: getattr(self, name).values[0] for name in ("day", "hour", "minute")}
        items = self.picked["items"]
        try:
            if self.picked["series"]:
                chosen["start"] = self.start.value if isinstance(self.start, discord.ui.TextInput) else self.start.values[0]
                chosen["count"] = self.count.values[0]
                items = pick_episodes(items, chosen["start"], int(chosen["count"]))
            dt = datetime.fromisoformat(chosen["day"]).replace(hour=int(chosen["hour"]), minute=int(chosen["minute"]), tzinfo=PH_TZ)
            if dt <= datetime.now(PH_TZ):
                raise ValueError(f"{dt:%I:%M %p} on {dt:%b} {dt.day} has already passed in the Philippines.")
        except ValueError as e:
            await interaction.response.send_message(f"❌ {e}", view=RetryView(self.cog, self.picked, chosen), ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        message = await add_schedule(self.cog, self.picked, items, dt, interaction.user.id, interaction.channel_id, chosen)
        sent = await interaction.followup.send(**message, wait=True)
        if "view" in message:
            message["view"].message = sent

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("Schedule form failed", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send("Something went wrong. Check `/schedule list` to see if it was scheduled.", ephemeral=True)


class RetryView(discord.ui.View):
    """Reopens the form with what was picked, since a modal can't show an error itself."""

    def __init__(self, cog, title: dict, chosen: dict):
        super().__init__(timeout=300)
        self.cog, self.title, self.chosen = cog, title, chosen

    @discord.ui.button(label="Change it", style=discord.ButtonStyle.primary)
    async def retry(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ScheduleForm(self.cog, self.title, self.chosen))


def _named(s: dict) -> str:
    return f"**{discord.utils.escape_markdown(str(s.get('title') or 'Unknown')[:100])}**"


def _span(dt: datetime, duration) -> str:
    """Start, and end when the runtime is known, in each viewer's own timezone."""
    ts = int(dt.timestamp())
    return f"<t:{ts}:f>" + (f" to <t:{ts + duration}:t>" if isinstance(duration, int) else "")


async def add_schedule(cog, title: dict, items: list, dt: datetime, user_id: int, channel_id: int,
                       chosen: dict | None = None, anyway: bool = False) -> dict:
    """Schedule `items` (label, leaf) back to back from `dt`. Returns keyword arguments for send().

    Another schedule starting that minute is refused; one it overlaps is asked about first, unless
    `anyway`. `chosen` is what was picked in the form, to reopen it."""
    playlist = await asyncio.to_thread(cog.vlc.get_playlist)
    if playlist is None:
        return {"content": "❌ VLC isn't answering, so nothing was scheduled. Try again in a moment."}
    uris = [leaf.get("uri") for leaf in playlist.findall(".//leaf")]
    if any(leaf.get("uri") not in uris for _, leaf in items):
        cog._titles_cache = (0, None)
        return {"content": f"❌ {title['name']} changed in the playlist just now, so nothing was scheduled. Run the command again."}
    first = items[0][1]

    def lengths():
        fill_durations(list(cog.scheduled), dt)
        return total_seconds(MediaUtils.resolve_duration(leaf) for _, leaf in items)
    duration = await asyncio.to_thread(lengths)
    labels = [label for label, _ in items if label]
    entry = {
        "number": uris.index(first.get("uri")) + 1,
        "title": f"{title['name']} {labels[0]}" if labels else title["name"],
        "uri": first.get("uri"), "dt": dt, "user": user_id, "channel": channel_id,
        "duration": duration,
    }
    if labels:
        entry["episodes"] = labels
        entry["then"] = [leaf.get("uri") for _, leaf in items[1:]]
    # No awaits from here to the append, so two people can't take the same time at once
    if dt <= datetime.now(PH_TZ):
        return {"content": "❌ That time has passed, so nothing was scheduled."}
    same, overlaps, unsure = find_clashes(cog.scheduled, dt, duration)
    ask = lambda can_force: ClashView(cog, title, items, dt, user_id, channel_id, chosen, can_force)
    if same:
        message = {"content": f"❌ {_named(same)} is already scheduled for <t:{int(dt.timestamp())}:F>, so nothing was scheduled. "
                              "Only one thing can start at a time."}
        return {**message, "view": ask(False)} if chosen else message
    if overlaps and not anyway:
        listed = "\n".join(f"• {_named(s)}, {_span(s['dt'], s.get('duration'))}" for s in overlaps[:10])
        more = f"\n• and {len(overlaps) - 10} more" if len(overlaps) > 10 else ""
        return {"content": f"⚠️ **Not scheduled yet.** {_named(entry)}, {_span(dt, duration)}, overlaps:\n{listed}{more}\n"
                           "Whichever starts later will cut the other off.", "view": ask(True)}
    cog.scheduled.append(entry)
    cog._save_schedule_backup()
    entry["tmdb"] = await asyncio.to_thread(tmdb_info, cog.tmdb, entry)
    cog._save_schedule_backup()
    note = f"\n⚠️ This might overlap {_named(unsure[0])}, {_span(unsure[0]['dt'], None)}. I couldn't read how long the first one runs." if unsure else ""
    return {"content": f"✅ **Scheduled**{note}", "embed": schedule_card(entry, datetime.now(PH_TZ)), "view": UndoView(cog, entry)}


class _OwnerView(discord.ui.View):
    """Buttons that go away after UNDO_SECONDS, once `message` is set."""

    message = None

    def __init__(self):
        super().__init__(timeout=UNDO_SECONDS)

    async def on_timeout(self) -> None:
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


class ClashView(_OwnerView):
    """For a schedule that collides with another: change it, or keep it anyway when it only overlaps."""

    def __init__(self, cog, title, items, dt, user_id, channel_id, chosen, can_force: bool):
        super().__init__()
        self.cog, self.title, self.user_id, self.chosen = cog, title, user_id, chosen
        self.args = (cog, title, items, dt, user_id, channel_id, chosen)
        if not chosen:  # Typed as !schedule, so there's no form to reopen
            self.remove_item(self.change)
        if not can_force:
            self.remove_item(self.force)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("Only the person scheduling this can choose.", ephemeral=True)
        return False

    @discord.ui.button(label="Change it", style=discord.ButtonStyle.primary)
    async def change(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ScheduleForm(self.cog, self.title, self.chosen))

    @discord.ui.button(label="Schedule anyway", style=discord.ButtonStyle.secondary)
    async def force(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Scheduling…", view=None)
        message = await add_schedule(*self.args, anyway=True)
        sent = await interaction.edit_original_response(**{"view": None, **message})
        if "view" in message:
            message["view"].message = sent


class UndoView(_OwnerView):
    """Undo button for whoever just scheduled something."""

    def __init__(self, cog, entry: dict):
        super().__init__()
        self.cog, self.entry = cog, entry

    @discord.ui.button(label="Undo", style=discord.ButtonStyle.secondary)
    async def undo(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.entry["user"]:
            await interaction.response.send_message("Only the person who scheduled this can undo it. `/schedule remove` works too.", ephemeral=True)
            return
        self.stop()
        waiting = any(s is self.entry for s in self.cog.scheduled)
        if waiting:
            self.cog._drop(self.entry)
        text = "🗑️ **Schedule removed**" if waiting else "This schedule already started or was removed."
        await interaction.response.edit_message(content=text, view=None)


class RemoveView(discord.ui.View):
    """Dropdown of the next schedules, to remove one or more."""

    def __init__(self, cog):
        super().__init__(timeout=300)
        self.cog = cog
        self.entries = sorted(cog.scheduled, key=lambda s: s["dt"])[:MAX_OPTIONS]
        self.pick = discord.ui.Select(
            placeholder="Pick what to remove", max_values=len(self.entries),
            options=[discord.SelectOption(
                label=str(s.get("title") or "Unknown")[:100], value=str(i),
                description=f"{s['dt'].astimezone(PH_TZ):%a %b %d, %I:%M %p} PH time"
                            + (f" · {len(s['episodes'])} episodes" if len(s.get("episodes") or ()) > 1 else ""),
            ) for i, s in enumerate(self.entries)],
        )
        self.pick.callback = self._remove
        self.add_item(self.pick)

    async def _remove(self, interaction: discord.Interaction) -> None:
        picked = [self.entries[int(i)] for i in self.pick.values]
        for entry in picked:
            self.cog._drop(entry)
        self.stop()
        names = "\n".join(f"• {discord.utils.escape_markdown(str(s.get('title') or 'Unknown'))}" for s in picked)
        await interaction.response.edit_message(content=f"🗑️ Removed from the schedule:\n{names}"[:2000], view=None)
