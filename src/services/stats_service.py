import json
import logging
import os
import re
import shutil
import time
from collections import Counter
from datetime import date, datetime
from itertools import combinations

from ..utils.media_utils import MediaUtils

logger = logging.getLogger(__name__)

FINISHED_FRACTION = 0.85  # Share of the runtime a viewer must see; leaves room for credits
BUCKET_SECONDS = 60
RECENT_MIN_SECONDS = 300  # Room time before a title counts as viewed, so a channel-hop doesn't list it
RECENT_KEEP = 20
HISTORY_KEEP = 100  # Titles kept per person for /history
POSTER_RETRY_SECONDS = 3600  # TMDB returns nothing on errors as well as on no match, so try again later


class StatsService:
    """Per-user watch time and finished titles, kept in a local JSON file."""

    def __init__(self, path: str = "watch_stats.json", excluded=()):
        self.path = path
        self.excluded = {str(user_id) for user_id in excluded}
        # Recently viewed titles live in their own file so the ladder file keeps its format
        self.recent_path = f"{os.path.splitext(path)[0]}_recent.json"
        self.users = self._load(self.path, {})
        self.recent = self._load(self.recent_path, [])
        for entry in self.recent:
            # 1.22 kept {user_id: name} and one room total; the total becomes each viewer's time
            total = entry.pop("seconds", 0)
            for user_id, viewer in entry["viewers"].items():
                if isinstance(viewer, str):
                    entry["viewers"][user_id] = {"name": viewer, "seconds": total}
        self.history_path = f"{os.path.splitext(path)[0]}_history.json"
        self.history = self._load(self.history_path, None)
        if self.history is None:
            self.history = {}
            self._seed_history()
        # Lifetime hours per title, never trimmed: {"info": {key: name, poster, ...},
        # "seconds": {user_id: {key: {"YYYY-MM": seconds}}}}
        self.titles_path = f"{os.path.splitext(path)[0]}_titles.json"
        self.titles = self._load(self.titles_path, None)
        if self.titles is None:
            self._seed_titles()

    @staticmethod
    def _load(path: str, empty):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return empty
        except ValueError as e:
            # Keep the bad file: the next save would otherwise wipe it for good
            logger.error(f"Unreadable {path}, moving it to {path}.corrupt: {e}")
            os.replace(path, f"{path}.corrupt")
            return empty

    def save(self) -> None:
        for path, data in (
            (self.path, self.users), (self.recent_path, self.recent),
            (self.history_path, self.history), (self.titles_path, self.titles),
        ):
            tmp_path = f"{path}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp_path, path)

    def record_view(self, key: str | None, name: str, episode: str | None, viewers: dict, seconds: int,
                    when: datetime | None = None) -> dict | None:
        """Note that non-excluded `viewers` ({user_id: name}) watched `key` for `seconds`.

        Playback with only excluded accounts (the streamer) in the room is ignored, so an
        empty room never shows up as viewed. Time is kept per viewer, so excluding someone
        later removes their share too. `when` is the local time, for the month the seconds are
        filed under. Returns the entry, newest first in `self.recent`.
        """
        watchers = {str(u): n for u, n in viewers.items() if str(u) not in self.excluded}
        if not key or not watchers:
            return None
        entry = next((e for e in self.recent if e["key"] == key), None)
        if entry is None:
            entry = {"key": key, "name": name, "viewers": {}}
        else:
            self.recent.remove(entry)
        self.recent.insert(0, entry)
        entry.update(name=name, episode=episode, last=int(time.time()))
        for user_id, viewer_name in watchers.items():
            viewer = entry["viewers"].setdefault(user_id, {"name": viewer_name, "seconds": 0})
            viewer["name"] = viewer_name
            viewer["seconds"] += seconds
            self._add_history(user_id, entry, seconds)
            self._add_title(user_id, entry, seconds, f"{when:%Y-%m}" if when else "")
        while len(self.recent) > RECENT_KEEP:
            # Drop the oldest title nobody really watched before any that was, so channel-hops
            # can't push viewed titles off the grid. The newest may still be counting up to it.
            self.recent.remove(next(
                (e for e in reversed(self.recent[1:]) if not self.is_viewed(e)), self.recent[-1]
            ))
        return entry

    def _seed_history(self) -> None:
        """First run with history: rebuild it from what's already kept. The recent list has
        dates and per-viewer time, so it goes on top, oldest first so the newest ends up first.
        Then each person's finished and part-watched titles from the ladder file that the
        recent list no longer holds, with no date. Delete the history file to run this again."""
        for entry in reversed(self.recent):
            for user_id, viewer in entry["viewers"].items():
                self._add_history(user_id, entry, viewer["seconds"])
        for user_id, user in self.users.items():
            titles = self.history.setdefault(user_id, [])
            # Finished first: a title moves there from progress, so it's the older of the two
            seen = [(k, None) for k in user.get("finished", [])]
            seen += [(k, len(minutes) * BUCKET_SECONDS) for k, minutes in user.get("progress", {}).items()]
            for stats_key, seconds in seen:
                key, name, episode = self._key_view(stats_key)
                mine = next((h for h in titles if h["key"] == key), None)
                if mine is None and len(titles) < HISTORY_KEEP:
                    # ponytail: an episode's show name is re-parsed from the lowercased key, so a
                    # show whose punctuation parses differently may get a second line
                    titles.append(mine := {"key": key, "name": name, "episode": episode, "seconds": 0})
                if mine is not None and seconds and "last" not in mine:
                    mine["seconds"] += seconds  # episodes of one season add up on one line
                if mine is not None and seconds is None:
                    mine["seen"] = True  # its minutes are gone once finished, so list it without them

    @staticmethod
    def _key_view(stats_key: str) -> tuple[str, str, str | None]:
        """(history key, name, episode label) for a ladder key such as "heat|1995" or
        "the office s02e03|": the same grouping the recent list uses, from the key alone."""
        title, _, year = stats_key.partition("|")
        show, season, episode, _ = MediaUtils.parse_tv_filename(title)
        if show and episode:
            return f"tv|{show.lower()}|{season}", show.title(), f"S{int(season or 0):02d}E{int(episode):02d}"
        long = re.fullmatch(r"(.+) s(\d+)e(\d{3,})", title)  # "one piece s00e1084"
        if long:
            return f"tv|{long[1]}|{int(long[2])}", long[1].title(), f"S{long[2]}E{long[3]}"
        name = title.title()
        return stats_key, f"{name} ({year})" if year else name, None

    def _add_history(self, user_id: str, entry: dict, seconds: int) -> None:
        """Move `entry`'s title to the top of the person's history and add `seconds` to it.
        Title, link, poster and uri come along once the recent entry has them."""
        titles = self.history.setdefault(user_id, [])
        mine = next((h for h in titles if h["key"] == entry["key"]), None)
        if mine is None:
            mine = {"key": entry["key"], "seconds": 0}
        else:
            titles.remove(mine)
        titles.insert(0, mine)
        mine.update({k: entry[k] for k in ("name", "episode", "last", "title", "url", "poster", "uri") if k in entry})
        mine["seconds"] += seconds
        del titles[HISTORY_KEEP:]

    def _seed_titles(self) -> None:
        """First run with lifetime totals: start from the history, whose hours have no month ("")."""
        self.titles = {"info": {}, "seconds": {}}
        for user_id, entries in self.history.items():
            for entry in entries:
                if entry["seconds"]:
                    self._add_title(user_id, entry, entry["seconds"], "")

    def _add_title(self, user_id: str, entry: dict, seconds: int, month: str) -> None:
        months = self.titles["seconds"].setdefault(user_id, {}).setdefault(entry["key"], {})
        months[month] = months.get(month, 0) + seconds
        self._update_info(entry["key"], entry)

    def _update_info(self, key: str, entry: dict) -> None:
        """Keep the latest details of a title, without an empty lookup wiping a poster we have."""
        info = self.titles["info"].setdefault(key, {})
        info.update({
            k: entry[k] for k in ("name", "episode", "title", "url", "poster", "poster_checked", "uri")
            if k in entry and (entry[k] is not None or not info.get(k))
        })

    def user_history(self, user_id) -> list:
        """The person's titles, newest first, that they were in the room for RECENT_MIN_SECONDS of.
        Empty for excluded accounts. A movie they finished carries "finished": True."""
        user_id = str(user_id)
        if user_id in self.excluded:
            return []
        finished = set(self.users.get(user_id, {}).get("finished", ()))
        return [
            {**h, "finished": h["key"] in finished}
            for h in self.history.get(user_id, []) if h["seconds"] >= RECENT_MIN_SECONDS or h.get("seen")
        ]

    def set_history_poster(self, user_id, key: str, card: dict) -> None:
        """Store a TMDB card (title, url, poster) on the person's history entry for `key`,
        and on the title's lifetime record."""
        if key in self.titles["info"]:
            self._update_info(key, card)
        mine = next((h for h in self.history.get(str(user_id), []) if h["key"] == key), None)
        if mine is not None:
            mine.update(card)

    def is_viewed(self, entry: dict) -> bool:
        """Someone not excluded has been in the room for RECENT_MIN_SECONDS of it."""
        return any(
            v["seconds"] >= RECENT_MIN_SECONDS
            for user_id, v in entry["viewers"].items() if user_id not in self.excluded
        )

    def poster_due(self, limit: int, now: float) -> dict | None:
        """First of the `limit` shown entries still without a poster: never looked up, or
        looked up with no result over POSTER_RETRY_SECONDS ago."""
        shown = [e for e in self.recent if self.is_viewed(e)][:limit]
        return next((
            e for e in shown
            if "poster" not in e
            or (e["poster"] is None and now - e.get("poster_checked", 0) >= POSTER_RETRY_SECONDS)
        ), None)

    def recently_viewed(self, limit: int = 5) -> list:
        """Newest viewed entries, as copies holding only viewers who aren't excluded now,
        so adding someone to STATS_EXCLUDED_USER_IDS hides them from past cards too."""
        return [
            {**e, "viewers": {u: v for u, v in e["viewers"].items() if u not in self.excluded}}
            for e in self.recent if self.is_viewed(e)
        ][:limit]

    def record(self, viewers: dict, title_key: str | None, position: int, length: int, seconds: int,
               when: datetime | None = None) -> None:
        """Credit each viewer ({user_id: name}) for `seconds` at `position` of a `length`-second title.

        Progress is the set of minutes seen rather than a running total, so rewinds
        don't count twice and skipped parts don't count at all. `when` is the local time the
        seconds are filed under, by hour of day and by date.
        """
        bucket = position // BUCKET_SECONDS
        needed = -(-length // BUCKET_SECONDS) * FINISHED_FRACTION
        for user_id, name in viewers.items():
            user = self.users.setdefault(str(user_id), {"name": name, "seconds": 0, "finished": [], "progress": {}})
            user["name"] = name
            user["seconds"] += seconds
            if when:
                for field, slot in (("hours", f"{when:%Y-%m}T{when.hour}"), ("days", when.date().isoformat())):
                    totals = user.setdefault(field, {})  # missing in files from before 1.36
                    totals[slot] = totals.get(slot, 0) + seconds
            together = user.setdefault("with", {})
            for other in map(str, viewers):
                if other != str(user_id):
                    slot = f"{other}|{when:%Y-%m}" if when else other
                    together[slot] = together.get(slot, 0) + seconds
            if not title_key or length <= 0 or title_key in user["finished"]:
                continue
            seen = user["progress"].setdefault(title_key, [])
            if bucket not in seen:
                seen.append(bucket)
            if len(seen) >= needed:
                user["finished"].append(title_key)
                if when:
                    user.setdefault("finished_on", {})[title_key] = when.date().isoformat()
                del user["progress"][title_key]

    def set_aside(self, keys: set) -> int:
        """Stop counting these ladder keys, keeping their data under each person's "set_aside".
        Returns how many entries moved."""
        moved = 0
        for user_id, user in self.users.items():
            fields = {
                "finished": {k: True for k in user["finished"] if k in keys},
                "progress": {k: v for k, v in user["progress"].items() if k in keys},
                "finished_on": {k: v for k, v in user.get("finished_on", {}).items() if k in keys},
                "seconds": {k: v for k, v in self.titles["seconds"].get(user_id, {}).items() if k in keys},
            }
            if not any(fields.values()):
                continue
            for field, entries in fields.items():
                user.setdefault("set_aside", {}).setdefault(field, {}).update(entries)
                moved += len(entries)
            user["finished"] = [k for k in user["finished"] if k not in keys]
            for source, field in ((user["progress"], "progress"), (user.get("finished_on"), "finished_on"),
                                  (self.titles["seconds"].get(user_id), "seconds")):
                for key in fields[field]:
                    del source[key]
        if moved:
            self.save()
        return moved

    def refile(self, moves: dict) -> None:
        """Move titles that were filed as movies to their show: {old key: (show key, name, episode label,
        new ladder key or None)}. Hours add up; posters are looked up again. The files are copied first."""
        for path in (self.path, self.recent_path, self.history_path, self.titles_path):
            backup = f"{os.path.splitext(path)[0]}.before-1.44.1.json"
            if os.path.exists(path) and not os.path.exists(backup):
                shutil.copy2(path, backup)

        def moved(entry: dict, key: str) -> dict:
            new, name, episode, _ = moves[key]
            kept = {k: v for k, v in entry.items() if k not in ("title", "url", "poster", "poster_checked")}
            return {**kept, **({"key": new} if "key" in entry else {}), "name": name, "episode": episode}

        def merged(entries: list, add) -> list:
            """Newest first, as given: a show's newest entry stays and the others add to it."""
            shows = {}
            for entry in entries:
                entry = moved(entry, entry["key"]) if entry["key"] in moves else entry
                if entry["key"] in shows:
                    add(shows[entry["key"]], entry)
                else:
                    shows[entry["key"]] = entry
            return list(shows.values())

        def add_history(show, entry):
            show["seconds"] += entry["seconds"]

        def add_recent(show, entry):
            for user_id, viewer in entry["viewers"].items():
                show["viewers"].setdefault(user_id, {**viewer, "seconds": 0})["seconds"] += viewer["seconds"]

        self.recent = merged(self.recent, add_recent)
        self.history = {user_id: merged(entries, add_history) for user_id, entries in self.history.items()}
        info = self.titles["info"]
        for key in [k for k in info if k in moves]:
            old = info.pop(key)
            info.setdefault(moves[key][0], moved(old, key))
        for titles in self.titles["seconds"].values():
            for key in [k for k in titles if k in moves]:
                show = titles.setdefault(moves[key][0], {})
                for month, seconds in titles.pop(key).items():
                    show[month] = show.get(month, 0) + seconds
        ladder = {key: move[3] for key, move in moves.items() if move[3]}
        for user in self.users.values():
            user["finished"] = list(dict.fromkeys(ladder.get(k, k) for k in user["finished"]))
            for field in ("progress", "finished_on"):
                if field in user:
                    user[field] = {ladder.get(k, k): v for k, v in user[field].items()}
        self.save()

    def _titles(self, user_id: str) -> tuple[set, set]:
        """(finished, unfinished) ladder keys, all-time. Titles seen for under
        RECENT_MIN_SECONDS are left out, so channel-hops don't count."""
        user = self.users[user_id]
        return set(user["finished"]), {
            key for key, minutes in user["progress"].items() if len(minutes) * BUCKET_SECONDS >= RECENT_MIN_SECONDS
        }

    # Recaps take a period: "" for all time, "2026" for a year or "2026-12" for a month. Dates
    # and months are stored as ISO text, so a period is simply the start of the ones it covers.

    def _seconds(self, user_id: str, period: str = "") -> int:
        """Watch time; for a period, from the daily totals."""
        user = self.users[user_id]
        if not period:
            return user["seconds"]
        return sum(sec for day, sec in user.get("days", {}).items() if day.startswith(period))

    def _ranked(self, period: str = "") -> list:
        """IDs of everyone with watch time, most first, without excluded accounts."""
        seconds = {u: self._seconds(u, period) for u in self.users if u not in self.excluded}
        return sorted((u for u in seconds if seconds[u]), key=lambda u: -seconds[u])

    def _watched(self, user_id: str, period: str = "") -> dict:
        """{title key: seconds} of the titles someone was in the room for RECENT_MIN_SECONDS of.
        A show's season is one title here."""
        totals = {
            key: sum(sec for month, sec in months.items() if month.startswith(period))
            for key, months in self.titles["seconds"].get(user_id, {}).items()
        }
        return {key: sec for key, sec in totals.items() if sec >= RECENT_MIN_SECONDS}

    def _recap(self, user_ids: list, period: str = "", top: int = 5) -> dict:
        """The numbers over one or more people; a title several of them saw counts once,
        while times add up per person."""
        hours, days, watched, all_days = Counter(), Counter(), Counter(), set()
        for user_id in user_ids:
            user = self.users[user_id]
            for slot, sec in user.get("hours", {}).items():  # "2026-12T23", or just "23" from 1.36
                if slot.startswith(period):
                    hours[int(slot.split("T")[-1])] += sec
            all_days.update(user.get("days", {}))
            days.update({day: sec for day, sec in user.get("days", {}).items() if day.startswith(period)})
            watched.update(self._watched(user_id, period))
        if period:
            # Minutes seen have no date, so count titles by their monthly hours instead
            movies = {key for key in watched if not key.startswith("tv|")}
            finished = {
                key for u in user_ids for key, day in self.users[u].get("finished_on", {}).items() if day.startswith(period)
            }
            counts = {"finished": len(finished)}
        else:
            finished, started = (set().union(*sets) for sets in zip(*(self._titles(u) for u in user_ids)))
            episodes = {key for key in finished | started if self._key_view(key)[2]}
            movies = (finished | started) - episodes
            counts = {"episodes": len(episodes), "finished": len(finished), "unfinished": len(started - finished)}
        def most_watched(shows: bool) -> list:
            # Ranked apart, so a season's many hours don't push out a movie the whole room saw
            ranked = [(key, sec) for key, sec in watched.most_common() if key.startswith("tv|") == shows]
            return [{**self.titles["info"][key], "key": key, "seconds": sec} for key, sec in ranked[:top]]

        seasons = {key: sec for key, sec in watched.items() if key.startswith("tv|")}
        return {
            **counts,
            "shows": len({key.split("|")[1] for key in seasons}),
            "seasons": len(seasons),
            "tv_seconds": sum(seasons.values()),
            "seconds": sum(self._seconds(u, period) for u in user_ids),
            "movies": movies,
            "decades": Counter(int(year) // 10 * 10 for _, _, year in (k.partition("|") for k in movies) if year),
            "hours": hours,
            "days": days,
            "since": min(all_days, default=None),
            "streak": self._streak(days),
            "top_movies": most_watched(shows=False),
            "top_shows": most_watched(shows=True),
        }

    @staticmethod
    def _streak(days: dict) -> int:
        """Longest run of consecutive days with at least RECENT_MIN_SECONDS watched."""
        best = run = 0
        previous = None
        for day in sorted(date.fromisoformat(d).toordinal() for d, sec in days.items() if sec >= RECENT_MIN_SECONDS):
            run = run + 1 if previous == day - 1 else 1
            best, previous = max(best, run), day
        return best

    def _tv(self, user_id: str, period: str = "") -> dict:
        """The TV part of _watched(): {season key: seconds}."""
        return {key: sec for key, sec in self._watched(user_id, period).items() if key.startswith("tv|")}

    def _shared(self, a: str, b: str, period: str = "") -> int:
        """How many titles both people have seen."""
        if period:
            return len(self._watched(a, period).keys() & self._watched(b, period).keys())
        return len(set().union(*self._titles(a)) & set().union(*self._titles(b)))

    def _together(self, a: str, b: str, period: str = "") -> int:
        """Seconds both people were in the room during playback."""
        total = 0
        for slot, sec in self.users[a].get("with", {}).items():  # "id|2026-12", or just "id" from 1.37.0
            other, _, month = slot.partition("|")
            if other == b and month.startswith(period):
                total += sec
        return total

    def wrapped(self, user_id, period: str = "") -> dict | None:
        """The numbers behind /wrapped, or None for excluded accounts and people with no watch time."""
        user_id = str(user_id)
        ranked = self._ranked(period)
        if user_id not in ranked:
            return None
        shared = {u: self._shared(user_id, u, period) for u in ranked if u != user_id}
        together = {u: self._together(user_id, u, period) for u in shared}
        twin = max(shared, key=shared.get, default=None)
        buddy = max(together, key=together.get, default=None)
        mine = self._tv(user_id, period).keys()
        seasons = {u: len(mine & self._tv(u, period).keys()) for u in shared}
        tv_twin = max(seasons, key=seasons.get, default=None)
        return {
            **self._recap([user_id], period),
            "tv_twin": (self.users[tv_twin]["name"], seasons[tv_twin]) if tv_twin and seasons[tv_twin] else None,
            "rank": ranked.index(user_id) + 1,
            "watchers": len(ranked),
            "twin": (self.users[twin]["name"], shared[twin]) if twin and shared[twin] else None,
            "buddy": (self.users[buddy]["name"], together[buddy])
            if buddy and together[buddy] >= RECENT_MIN_SECONDS else None,
        }

    def server_wrapped(self, period: str = "") -> dict | None:
        """The numbers behind /server-wrapped: everyone together. None without any watch time."""
        ranked = self._ranked(period)
        if not ranked:
            return None
        shared = {pair: self._shared(*pair, period) for pair in combinations(ranked, 2)}
        together = {pair: self._together(*pair, period) for pair in shared}
        duo = max(shared, key=shared.get, default=None)
        buddies = max(together, key=together.get, default=None)
        tv = {u: sum(self._tv(u, period).values()) for u in ranked}
        tv_fan = max(tv, key=tv.get)
        return {
            **self._recap(ranked, period),
            "tv_fan": (self.users[tv_fan]["name"], tv[tv_fan]) if tv[tv_fan] else None,
            "user_ids": ranked,
            "watchers": len(ranked),
            "leaders": [(self.users[u]["name"], self._seconds(u, period)) for u in ranked[:3]],
            "duo": (*(self.users[u]["name"] for u in duo), shared[duo]) if duo and shared[duo] else None,
            "buddies": (*(self.users[u]["name"] for u in buddies), together[buddies])
            if buddies and together[buddies] >= RECENT_MIN_SECONDS else None,
        }

    def ladders(self, limit: int = 10) -> tuple[list, list]:
        """Top (name, seconds) by watch time and top (name, count) by finished titles."""
        users = [u for user_id, u in self.users.items() if user_id not in self.excluded]
        hours = sorted(((u["name"], u["seconds"]) for u in users if u["seconds"]), key=lambda r: -r[1])
        finished = sorted(((u["name"], len(u["finished"])) for u in users if u["finished"]), key=lambda r: -r[1])
        return hours[:limit], finished[:limit]
