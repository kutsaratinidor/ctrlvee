

import asyncio
import discord
from discord.ext import commands, tasks
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import logging
import json
import os
import re
from urllib.parse import unquote
from ..config import Config
from ..utils.media_utils import MediaUtils

# Cross-platform timezone handling for PH time
def get_ph_timezone():
    try:
        return ZoneInfo("Asia/Manila")
    except ZoneInfoNotFoundError:
        try:
            # On Windows, try Singapore Standard Time (same UTC+8)
            return ZoneInfo("Singapore Standard Time")
        except Exception:
            from tzlocal import get_localzone
            # Fallback: use system local timezone (may be incorrect)
            return get_localzone()

PH_TZ = get_ph_timezone()


def format_schedule_time(dt) -> str:
    """PH time plus Discord timestamps, which each viewer's client renders in their own timezone."""
    if not isinstance(dt, datetime):
        return str(dt)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=PH_TZ)
    ts = int(dt.timestamp())
    return f"{dt.strftime('%Y-%m-%d %H:%M %Z')} · <t:{ts}:f> (<t:{ts}:R>)"
logger = logging.getLogger(__name__)


def _title_key(name: str):
    title, year = MediaUtils.parse_movie_filename(unquote(name or ""))
    norm = re.sub(r"\W+", " ", (title or "").lower()).strip()
    return (norm, year) if norm else None


def _resolve_schedule_index(entry: dict, items: list, exists=lambda uri: True):
    """0-based playlist index for a schedule, or None.

    Prefers the exact file (uri), so the schedule survives index shifts from
    playlist cleanup. If that file is gone from the playlist or from disk (e.g.
    replaced by an upgrade), falls back to the newest existing item with the same
    parsed title + year. A missing-on-disk exact match is still returned when no
    replacement exists, so an unreachable share doesn't silently skip the schedule.
    """
    uri = entry.get("uri")
    if not uri:  # legacy entries only stored the number
        idx = entry["number"] - 1
        return idx if 0 <= idx < len(items) else None
    exact = next((i for i, leaf in enumerate(items) if leaf.get("uri") == uri), None)
    if exact is not None and exists(uri):
        return exact

    def _key(name):
        # The episode too: "Show (2024) - S02E03" has a title key that stops at the year
        return _title_key(name), MediaUtils.parse_tv_filename(unquote(name or ""))[1:3]

    want = _key(uri.rsplit("/", 1)[-1])
    matches = [
        i for i, leaf in enumerate(items)
        if want[0] and i != exact and _key(leaf.get("name", "")) == want and exists(leaf.get("uri"))
    ]
    return matches[-1] if matches else exact


SCHEDULE_BACKUP_FILE = "schedule_backup.json"
SCHEDULE_CARDS_MAX = 10  # Discord's limit on embeds per message
SOON_SECONDS = 3600
LATE_SECONDS = 15 * 60  # How long a schedule that can't start is retried; later than this it isn't played
UNSURE_SECONDS = 4 * 3600  # How close schedules of unknown length get a note that they might overlap


def total_seconds(lengths) -> int | None:
    """Sum of runtimes; None as soon as one is unknown."""
    total = 0
    for length in lengths:
        if not isinstance(length, int):
            return None
        total += length
    return total


def fill_durations(scheduled: list, dt: datetime) -> None:
    """Read missing runtimes of schedules in the day before `dt`, which might still be playing then. Blocking."""
    for s in scheduled:
        if not isinstance(s.get("duration"), int) and 0 < (dt - s["dt"]).total_seconds() < 86400:
            s["duration"] = total_seconds(MediaUtils.probe_duration(uri) for uri in [s.get("uri"), *s.get("then", ())])


def find_clashes(scheduled: list, dt: datetime, duration: int | None) -> tuple:
    """What a schedule at `dt` running `duration` seconds collides with: (the one starting that same minute
    or None, those it overlaps, those within UNSURE_SECONDS where the earlier one's runtime is unknown)."""
    same, overlaps, unsure = None, [], []
    for s in sorted(scheduled, key=lambda s: s["dt"]):
        gap = (s["dt"] - dt).total_seconds()
        length = duration if gap > 0 else s.get("duration")  # Of whichever starts first
        if abs(gap) < 60:
            same = same or s
        elif not isinstance(length, int):
            if abs(gap) < UNSURE_SECONDS:
                unsure.append(s)
        elif abs(gap) < length:
            overlaps.append(s)
    return same, overlaps, unsure


def tmdb_info(tmdb, entry) -> dict:
    """TMDB details (see embed_info) for a schedule or queue card; {} when nothing matched."""
    raw = unquote(entry.get("uri") or entry.get("title") or "")
    try:
        embed, _ = tmdb.lookup_media_embed(raw, entry.get("uri"))
    except Exception:
        logger.exception(f"TMDB lookup failed for schedule {entry.get('title')}")
        return {}
    return embed_info(embed)


def embed_info(embed) -> dict:
    """Title, link, poster, rating, genres, plot, release date and runtime from a TMDB
    embed (movie or TV, as lookup_media_embed builds it); {} for no embed."""
    if not embed:
        return {}
    fields = {f.name: f.value for f in embed.fields}
    return {
        "title": embed.title, "url": embed.url, "poster": embed.thumbnail.url,
        "rating": fields.get("Rating"), "genre": fields.get("Genre"),
        "overview": embed.description or None,
        "release": fields.get("Release Date") or fields.get("First Air Date"),
        "runtime": fields.get("Runtime"),
    }


def schedule_card(entry: dict, now: datetime) -> discord.Embed:
    """One card per scheduled movie: poster, when (each viewer's own timezone and PH time),
    runtime and end time, rating and genres. Colour shows how soon: orange within the
    hour, green later today, blurple after that."""
    info = entry.get("tmdb") or {}
    dt = entry["dt"] if entry["dt"].tzinfo else entry["dt"].replace(tzinfo=PH_TZ)
    ts = int(dt.timestamp())
    until = (dt - now).total_seconds()
    if until < SOON_SECONDS:
        color, lead = discord.Color.orange(), "🔥 **Starting soon** · "
    elif dt.astimezone(PH_TZ).date() == now.astimezone(PH_TZ).date():
        color, lead = discord.Color.green(), "🌙 **Today** · "
    else:
        color, lead = discord.Color.blurple(), ""
    lines = [
        f"{lead}<t:{ts}:F> · <t:{ts}:R>",
        f"🇵🇭 {dt.astimezone(PH_TZ).strftime('%a %b %d, %I:%M %p')} PH time",
    ]
    episodes = entry.get("episodes") or []
    if len(episodes) > 4:
        lines.append(f"📺 {episodes[0]} to {episodes[-1]} · {len(episodes)} episodes")
    elif episodes:
        lines.append(f"📺 {', '.join(episodes)}")
    duration = entry.get("duration")
    if isinstance(duration, int) and duration > 0:
        lines.append(f"⏱️ {duration // 3600}h {duration % 3600 // 60:02d}m · ends <t:{ts + duration}:t>")
    meta = " · ".join(v for v in (info.get("rating"), info.get("genre")) if v)
    if meta:
        lines.append(meta)
    by = f"<@{entry['user']}>" if entry.get("user") else "someone"
    lines.append(f"🎞️ Playlist #{entry['number']} · scheduled by {by}")
    title = info.get("title") or entry.get("title") or "Unknown"
    embed = discord.Embed(title=title[:256], url=info.get("url"), description="\n".join(lines), color=color)
    if info.get("poster"):
        embed.set_thumbnail(url=info["poster"])
    return embed


from src.services.tmdb_service import TMDBService
from ..utils.command_utils import format_cmd_inline

class Scheduler(commands.Cog):
    def __init__(self, bot, vlc_controller):
        self.bot = bot
        self.vlc = vlc_controller
        self.tmdb = TMDBService()
        self.scheduled = self._load_schedule_backup()
        self.pre_announce_sent = set()  # (number, dt) tuples
        self.check_schedules.start()
    def __init__(self, bot, vlc_controller):
        self.bot = bot
        self.vlc = vlc_controller
        self.tmdb = TMDBService()
        self.scheduled = self._load_schedule_backup()
        self.check_schedules.start()

    def cog_unload(self):
        self.check_schedules.cancel()
        self._save_schedule_backup()

    def _save_schedule_backup(self):
        try:
            with open(SCHEDULE_BACKUP_FILE, "w") as f:
                json.dump(self.scheduled, f, default=str)
        except Exception as e:
            logger.error(f"Error saving schedule backup: {e}")

    def _load_schedule_backup(self):
        if os.path.exists(SCHEDULE_BACKUP_FILE):
            try:
                with open(SCHEDULE_BACKUP_FILE, "r") as f:
                    data = json.load(f)
                # Convert dt strings back to datetime
                for s in data:
                    if isinstance(s.get("dt"), str):
                        s["dt"] = datetime.fromisoformat(s["dt"])
                return data
            except Exception as e:
                logger.error(f"Error loading schedule backup: {e}")
        return []

    def _uri_exists(self, uri) -> bool:
        path = self.vlc._uri_to_path(uri)
        return bool(path) and self.vlc._file_exists_robust(path)

    def _find_due(self, due: list) -> list:
        """(schedule, 0-based index, playlist leaf) for each, the last two None when not found. Blocking."""
        playlist = self.vlc.get_playlist()
        items = playlist.findall('.//leaf') if playlist is not None else []
        found = ((s, _resolve_schedule_index(s, items, self._uri_exists)) for s in due)
        return [(s, idx, items[idx] if idx is not None else None) for s, idx in found]

    async def _rebind_due_schedules(self, now) -> dict:
        """Resolve schedules due within 10 minutes; update number/uri if the item moved."""
        due = [s for s in self.scheduled if (s["dt"] - now).total_seconds() <= 600]
        if not due:
            return {}
        resolved, changed = {}, False
        for s, idx, leaf in await asyncio.to_thread(self._find_due, due):
            resolved[id(s)] = (idx, leaf)
            if idx is None:
                continue
            if s["number"] != idx + 1 or (s.get("uri") and s["uri"] != leaf.get("uri")):
                logger.info(f"Rebinding schedule '{s.get('title')}' #{s['number']} -> #{idx + 1} ({leaf.get('name')})")
                s["number"] = idx + 1
                s["uri"] = leaf.get("uri") or s.get("uri")
                changed = True
        if changed:
            self._save_schedule_backup()
        return resolved

    async def _start(self, s: dict, leaf) -> bool:
        """Play a due schedule's item; False when VLC didn't take the command."""
        if s.get("tried") and leaf.get("current") is not None:
            # VLC may have started it on the last try without answering; don't restart the movie
            status = await asyncio.to_thread(self.vlc.get_status)
            if status is not None and status.findtext("state") == "playing":
                return True
        s["tried"] = True
        return await asyncio.to_thread(self.vlc.play_item, leaf.get("id")) is not None

    async def _queue_rest(self, s: dict) -> str:
        """Queue the episodes after the first of a series schedule; what to say about it."""
        found = await asyncio.to_thread(self._find_due, [{"uri": uri, "number": 0} for uri in s["then"]])
        items = [(leaf.get("id"), leaf.get("name")) for _, _, leaf in found if leaf is not None]
        if items:
            await asyncio.to_thread(self.vlc.queue_after_current, items)
        labels = s["episodes"][1:]
        gone = [label for label, (_, _, leaf) in zip(labels, found) if leaf is None]
        text = f" Up next: {', '.join(label for label in labels if label not in gone)}." if items else ""
        return text + (f" ⚠️ No longer in the playlist: {', '.join(gone)}." if gone else "")

    def _drop(self, s: dict) -> None:
        self.scheduled = [other for other in self.scheduled if other is not s]
        self._save_schedule_backup()

    async def _tell(self, s: dict, msg: str) -> None:
        """Send to the announce channels and the one the schedule was made in."""
        for cid in {*(Config.get_announce_channel_ids() or []), *([s["channel"]] if s.get("channel") else [])}:
            try:
                channel = self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
                await channel.send(msg)
            except Exception as e:
                logger.warning(f"Schedule message to channel {cid} failed: {e}")

    @commands.command(name="schedule")
    @commands.has_any_role(*Config.ALLOWED_ROLES)
    async def schedule_movie(self, ctx, number: int, date: str, time: str):
        """Schedule a movie by playlist number and PH time.

        Usage: shown with the configured command prefix.
        """
        from .schedule_form import add_schedule  # It imports this module
        try:
            dt = datetime.strptime(f"{date} {time}", "%Y-%m-%d %H:%M").replace(tzinfo=PH_TZ)
        except ValueError:
            await ctx.send(f"❌ Invalid date/time format. Use: {format_cmd_inline('schedule <number> <YYYY-MM-DD> <HH:MM>')}")
            return
        if dt <= datetime.now(PH_TZ):
            await ctx.send("❌ Scheduled time must be in the future (PH time).")
            return
        async with ctx.typing():
            playlist = await asyncio.to_thread(self.vlc.get_playlist)
            items = playlist.findall('.//leaf') if playlist is not None else []
            if not 1 <= number <= len(items):
                await ctx.send(f"❌ Item number {number} is out of bounds. There are {len(items)} items in the playlist.")
                return
            leaf = items[number - 1]
            title = {"name": MediaUtils.clean_movie_title(leaf.get("name", "Unknown"))}
            message = await add_schedule(self, title, [("", leaf)], dt, ctx.author.id, ctx.channel.id)
        sent = await ctx.send(**message)
        if "view" in message:
            message["view"].message = sent

    async def schedule_list_message(self) -> dict:
        """send() arguments for the schedule list: a header line and one card per movie,
        soonest first. TMDB details are looked up once per schedule and kept with it."""
        if not self.scheduled:
            return {"content": "Nothing scheduled."}
        upcoming = sorted(self.scheduled, key=lambda x: x["dt"])
        shown = upcoming[:SCHEDULE_CARDS_MAX]
        missing = [s for s in shown if "tmdb" not in s]
        if missing:
            # ponytail: one at a time, because TMDBService keeps the last match score on itself;
            # only the first list after scheduling waits on these
            infos = await asyncio.to_thread(lambda: [tmdb_info(self.tmdb, s) for s in missing])
            for s, info in zip(missing, infos):
                s["tmdb"] = info
            self._save_schedule_backup()
        header = f"🎬 **Upcoming Screenings** · {len(upcoming)} scheduled"
        if len(upcoming) > len(shown):
            header += f" (showing the next {len(shown)})"
        now = datetime.now(PH_TZ)
        return {"content": header, "embeds": [schedule_card(s, now) for s in shown]}

    @commands.command(name="schedules")
    @commands.has_any_role(*Config.ALLOWED_ROLES)
    async def list_schedules(self, ctx):
        """List all upcoming scheduled movies."""
        async with ctx.typing():
            message = await self.schedule_list_message()
        await ctx.send(**message)

    @commands.command(name="unschedule")
    @commands.has_any_role(*Config.ALLOWED_ROLES)
    async def unschedule(self, ctx, number: int):
        """Remove all schedules for a given movie number."""
        before = len(self.scheduled)
        self.scheduled = [s for s in self.scheduled if s["number"] != number]
        self._save_schedule_backup()
        after = len(self.scheduled)
        if before == after:
            await ctx.send(f"No schedules found for item #{number}.")
        else:
            await ctx.send(f"Removed all schedules for item #{number}.")

    @tasks.loop(seconds=30)
    async def check_schedules(self):
        from src.config import Config
        now = datetime.now(PH_TZ)
        # Pre-announce 10 minutes before
        # Safeguard: ensure pre_announce_sent always exists
        if not hasattr(self, 'pre_announce_sent') or self.pre_announce_sent is None:
            self.pre_announce_sent = set()
        try:
            resolved = await self._rebind_due_schedules(now)
        except Exception as e:
            logger.error(f"Error resolving scheduled items: {e}")
            resolved = {}
        for s in self.scheduled:
            pre_announce_key = (s['number'], s['dt'])
            if pre_announce_key not in self.pre_announce_sent:
                delta = (s['dt'] - now).total_seconds()
                if 0 < delta <= 600:  # 10 minutes
                    announce_ids = Config.get_announce_channel_ids()
                    channel_ids = set(announce_ids or [])
                    # Also notify the original scheduling channel for visibility
                    try:
                        if s.get('channel'):
                            channel_ids.add(s['channel'])
                    except Exception:
                        pass
                    role_id = getattr(Config, 'WATCH_ANNOUNCE_ROLE_ID', 0)
                    mention = f'<@&{role_id}>' if role_id else ''
                    for cid in channel_ids:
                        channel = self.bot.get_channel(cid)
                        if not channel:
                            try:
                                channel = await self.bot.fetch_channel(cid)
                            except Exception:
                                continue
                        try:
                            msg = f"{mention} ⏰ Reminder: Scheduled item #{s['number']} ({s.get('title', 'Unknown')}) will start in 10 minutes!"
                            await channel.send(msg.strip())
                        except Exception:
                            pass
                    self.pre_announce_sent.add(pre_announce_key)
        # Run scheduled movies
        for s in [s for s in self.scheduled if s["dt"] <= now]:
            try:
                idx, leaf = resolved.get(id(s), (None, None))
                label = f"Scheduled item #{s['number']} ({s.get('title', 'Unknown')})"
                late = (now - s["dt"]).total_seconds() > LATE_SECONDS
                if late or leaf is None or not await self._start(s, leaf):
                    if late:
                        self._drop(s)
                        logger.warning(f"{label} could not start within {LATE_SECONDS // 60} minutes; giving up")
                        await self._tell(s, f"⚠️ {label} couldn't start on time, so it was skipped. Schedule it again to watch it.")
                    else:
                        logger.warning(f"{label} could not start; trying again")
                    continue
                # Off the list before announcing, so a restart meanwhile doesn't play it again
                self._drop(s)
                rest = ""
                if s.get("then"):
                    try:
                        rest = await self._queue_rest(s)
                    except Exception:
                        logger.exception("Queueing the scheduled episodes failed")
                        rest = " ⚠️ I couldn't queue the episodes after it."
                role_id = getattr(Config, 'WATCH_ANNOUNCE_ROLE_ID', 0)
                mention = f'<@&{role_id}>' if role_id else ''
                await self._tell(s, f"{mention} 🎬 {label} is now playing!{rest}".strip())
                # Announce like a play command does. The monitor only announces on a track
                # or state change, so a scheduled title that was already playing got none.
                playback_cog = self.bot.get_cog('PlaybackCommands')
                if playback_cog:
                    try:
                        await playback_cog._announce_now_playing('command', leaf, idx + 1)
                    except Exception as e:
                        logger.error(f"Now Playing announce for schedule failed: {e}")
            except Exception as e:
                logger.error(f"Error running scheduled item: {e}")
