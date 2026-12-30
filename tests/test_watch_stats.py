"""Runnable self-check for watch stats (hours, finished titles, persistence).

Run from the repo root:  python tests/test_watch_stats.py
"""
import asyncio
import io
import json
import os
import sys
import types
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest import mock  # noqa: E402

import discord  # noqa: E402

from PIL import Image, ImageDraw  # noqa: E402

from src.cogs import stats as stats_cog  # noqa: E402
from src.cogs.stats import StatsCommands, build_stats_embed, stats_title_key, tmdb_card, view_info  # noqa: E402
from src.config import Config  # noqa: E402
from src.utils import poster_grid, wrapped_poster  # noqa: E402
from src.services.genre_service import GenreService  # noqa: E402
from src.services.stats_service import HISTORY_KEEP, RECENT_KEEP, StatsService  # noqa: E402
from src.services.tmdb_service import TMDBService  # noqa: E402


def _card(title, poster):
    return discord.Embed(title=title, url=f"https://t/{title}").set_thumbnail(url=poster)


def _tmdb(movie=None, tv=None):
    """Real TMDBService matching over stubbed lookups. movie/tv: (embed, match score)."""
    tmdb = TMDBService.__new__(TMDBService)

    def stub(hit):
        def lookup(*args, **kwargs):
            tmdb._last_match_score = hit[1] if hit else 0.0
            return hit[0] if hit else None
        return mock.Mock(side_effect=lookup)

    tmdb.get_movie_metadata, tmdb.get_tv_metadata = stub(movie), stub(tv)
    return tmdb


def build_stats_embeds(stats):
    """The embeds /stats sends, with poster downloads faked (see _fake_downloads)."""
    return asyncio.run(stats_cog.build_stats_message(stats))["embeds"]


def _jpeg(color):
    out = io.BytesIO()
    Image.new("RGB", (500, 750), color).save(out, "JPEG")
    return out.getvalue()


class _Downloads:
    """Stands in for requests.get: serves a solid-colour poster per URL, or fails for 'bad' ones."""

    def __init__(self):
        self.urls = []

    def __call__(self, url, timeout):
        self.urls.append(url)
        if "bad" in url:
            raise poster_grid.requests.ConnectionError("down")
        return types.SimpleNamespace(content=_jpeg((200, 30, 30)), raise_for_status=lambda: None)


def _leaf(filename):
    return ET.Element("leaf", {"name": filename, "uri": "file:///movies/" + filename.replace(" ", "%20")})


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "stats.json")
        stats = StatsService(path)
        assert build_stats_embed(stats).description == "No watch time recorded yet."

        ann, bob = {1: "Ann"}, {2: "Bob"}
        length = 600  # 10 minutes: 8.5 minutes seen is needed, so 9 buckets

        # Rewatching one minute adds hours but no progress
        for _ in range(20):
            stats.record(ann, "heat|1995", 30, length, 30)
        assert stats.users["1"]["seconds"] == 600
        assert stats.users["1"]["finished"] == []
        assert stats.users["1"]["progress"]["heat|1995"] == [0]

        # Progress survives a restart, so two nights add up
        for minute in range(1, 5):
            stats.record(ann, "heat|1995", minute * 60, length, 30)
        stats.save()
        stats = StatsService(path)
        for minute in range(5, 8):
            stats.record(ann, "heat|1995", minute * 60, length, 30)
        assert stats.users["1"]["finished"] == []
        stats.record(ann, "heat|1995", 8 * 60, length, 30)
        assert stats.users["1"]["finished"] == ["heat|1995"]
        assert "heat|1995" not in stats.users["1"]["progress"]

        # A replay adds hours but never a second finish
        for minute in range(10):
            stats.record(ann, "heat|1995", minute * 60, length, 30)
        assert stats.users["1"]["finished"] == ["heat|1995"]

        # Someone who skips most of the movie doesn't finish it
        stats.record(bob, "heat|1995", 590, length, 30)
        assert stats.users["2"]["finished"] == []

        # No runtime or no title (a live stream): hours only
        stats.record(bob, None, 0, 0, 30)
        stats.record(bob, "stream|", 0, 0, 30)
        assert stats.users["2"]["seconds"] == 90
        assert stats.users["2"]["progress"] == {"heat|1995": [9]}

        # Renames follow the user id; ladders rank by each measure
        stats.record({2: "Robert"}, None, 0, 0, 30)
        hours, finished = stats.ladders()
        assert hours[0][0] == "Ann" and hours[1] == ("Robert", 120)
        assert finished == [("Ann", 1)]
        embed = build_stats_embed(stats)
        assert "1. Ann — " in embed.fields[0].value and "2. Robert — 0.0 h" in embed.fields[0].value
        assert embed.fields[1].value == "1. Ann — 1"

        # Excluded users leave both ladders, and their totals stay in the file
        stats.excluded = {"1"}
        hours, finished = stats.ladders()
        assert [name for name, _ in hours] == ["Robert"] and finished == []
        assert stats.users["1"]["finished"] == ["heat|1995"]
        assert StatsService(path, excluded=[1]).excluded == {"1"}

        # A damaged file is kept aside, not overwritten by the next save
        with open(path, "w", encoding="utf-8") as f:
            f.write("{broken")
        assert StatsService(path).users == {}
        assert os.path.exists(f"{path}.corrupt")

    check_recently_viewed()
    check_tick()
    check_history_poster_retry()
    check_poster_without_raqm()
    check_poster_grid()
    check_daily_announcement()
    check_history()

    # An upgraded file is the same title; another year or episode is not
    assert stats_title_key(_leaf("Heat (1995) 720p.mkv")) == stats_title_key(_leaf("Heat.1995.2160p.UHD.BluRay.x265.mkv"))
    assert stats_title_key(_leaf("Heat (1995).mkv")) != stats_title_key(_leaf("Heat (2030).mkv"))
    assert stats_title_key(_leaf("Show.S01E01.mkv")) != stats_title_key(_leaf("Show.S01E02.mkv"))
    assert stats_title_key(None) is None
    # A year before the episode doesn't merge the show into one title; other keys stay as they were
    for name, key in (("Dark Matter (2024) - S02E03 - Title.mkv", "dark matter s02e03|2024"),
                      ("Dark.Matter.2024.S02E04.1080p.mkv", "dark matter s02e04|2024"),
                      ("Dark.Matter.S02E03.1080p.mkv", "dark matter s02e03|"), ("Ranma 1x04.mkv", "ranma 1x04|"),
                      ("Heat (1995).mkv", "heat|1995")):
        assert stats_title_key(_leaf(name)) == key, name
        assert (StatsService._key_view(key)[0] == view_info(_leaf(name))[0]), name
    check_merged_shows()
    check_refiled_anime()
    print("ok")


def check_merged_shows():
    """Old keys that made a whole show one movie are set aside, once, and never a real movie's."""
    with tempfile.TemporaryDirectory() as tmp:
        stats = StatsService(os.path.join(tmp, "stats.json"))
        when = datetime(2026, 12, 24, 20)
        for name in ("Dark Matter (2024) - S02E03.mkv", "Fargo (1996) - S01E01.mkv", "Fargo (1996).mkv", "Heat (1995).mkv"):
            stats.record_view(*view_info(_leaf(name)), {1: "Ann"}, 600, when)["uri"] = f"file:///x/{name.replace(' ', '%20')}"
            stats.record_view(*view_info(_leaf(name)), {1: "Ann"}, 600, when)  # the uri is copied on the next tick
        old = ["dark matter|2024", "fargo|1996", "heat|1995"]
        stats.users = {
            "1": {"name": "Ann", "seconds": 9000, "finished": list(old), "progress": {}, "finished_on": {k: "2026-12-24" for k in old}},
            "2": {"name": "Bob", "seconds": 900, "finished": [], "progress": {"dark matter|2024": list(range(9)), "heat|1995": [1]}},
        }
        stats.titles["seconds"]["2"] = {"dark matter|2024": {"": 540}}
        StatsCommands(mock.Mock(), mock.Mock(), stats)
        stats = StatsService(stats.path)
        ann, bob = stats.users["1"], stats.users["2"]
        assert ann["finished"] == ["fargo|1996", "heat|1995"] and set(ann["finished_on"]) == set(ann["finished"])
        assert bob["progress"] == {"heat|1995": [1]} and stats.titles["seconds"]["2"] == {}
        assert ann["set_aside"]["finished"] == {"dark matter|2024": True}
        assert bob["set_aside"]["progress"] == {"dark matter|2024": list(range(9))}
        assert bob["set_aside"]["seconds"] == {"dark matter|2024": {"": 540}} and ann["seconds"] == 9000
        with mock.patch.object(stats, "save") as save:
            StatsCommands(mock.Mock(), mock.Mock(), stats)
        assert not save.called


def check_refiled_anime():
    """Anime numbered "Show 2 - 22" that counted as movies moves to its show, once, with its hours."""
    def leaf(name, folder="/x"):
        return {"name": name, "uri": f"file://{folder}/{name}".replace(" ", "%20")}
    saiki = [leaf(f"Saiki Kusuo no Psi-nan 2 - {n}.mkv", "/Saiki/Season 02") for n in (21, 22)]
    frieren = [leaf(f"[Grp] Frieren - {n:02d} (1080p).mkv") for n in (4, 5)]
    assert view_info(saiki[1]) == ("tv|saiki kusuo no psi-nan 2|2", "Saiki Kusuo no Psi-nan 2", "S02E22")
    assert view_info(frieren[1]) == ("tv|frieren|None", "Frieren", "E05") and stats_title_key(frieren[1]) == "frieren s00e05|"
    assert stats_title_key(saiki[0]) != stats_title_key(saiki[1])
    long = stats_title_key(leaf("One Piece - 1084.mkv"))
    assert long == "one piece s00e1084|" and StatsService._key_view(long)[2] == "S00E1084"
    for movie in ("Heat (1995).mkv", "Halloween - 20 Years Later (1998).mkv", "Blade Runner 2049 (2017).mkv"):
        assert not view_info(leaf(movie))[0].startswith("tv|") and " s0" not in stats_title_key(leaf(movie)), movie

    with tempfile.TemporaryDirectory() as tmp:
        stats = StatsService(os.path.join(tmp, "stats.json"))
        old = {"saiki kusuo no psi nan 2|": saiki[1], "frieren 04|": frieren[0], "frieren 05|": frieren[1], "heat|1995": leaf("Heat (1995).mkv")}
        for month in (11, 12):
            for key, item in old.items():
                for _ in range(2):  # the uri and poster are copied on the next tick
                    entry = stats.record_view(key, key.title(), None, {1: "Ann", 2: "Bob"}, 600, datetime(2026, month, 1))
                    entry.update(uri=item["uri"], title="Chelsea FC", poster="https://wrong", poster_checked=1)
        stats.users = {
            "1": {"name": "Ann", "seconds": 9600, "days": {"2026-12-01": 9600}, "finished": list(old), "progress": {}, "finished_on": {k: "2026-12-01" for k in old}},
            "2": {"name": "Bob", "seconds": 9600, "days": {"2026-12-01": 9600}, "finished": [], "progress": {k: list(range(9)) for k in old}},
        }
        stats.save()
        before = {u: sum(sum(m.values()) for m in t.values()) for u, t in stats.titles["seconds"].items()}
        StatsCommands(mock.Mock(), mock.Mock(), stats)
        stats = StatsService(stats.path)

        shows = {"tv|saiki kusuo no psi-nan 2|2", "tv|frieren|None"}
        assert set(stats.titles["info"]) == {*shows, "heat|1995"} == {e["key"] for e in stats.recent} == {h["key"] for h in stats.history["1"]}
        assert {u: sum(sum(m.values()) for m in t.values()) for u, t in stats.titles["seconds"].items()} == before
        assert stats.titles["seconds"]["1"]["tv|frieren|None"] == {"2026-11": 2400, "2026-12": 2400}
        assert next(h for h in stats.history["2"] if h["key"] == "tv|frieren|None")["seconds"] == 4800
        assert next(e for e in stats.recent if e["key"] == "tv|frieren|None")["viewers"]["2"]["seconds"] == 4800
        for entry in (*stats.recent, *stats.history["1"], *({"key": k, **i} for k, i in stats.titles["info"].items())):
            assert ("poster" in entry) == (entry["key"] == "heat|1995"), entry
        # One episode keeps being finished; the key all of Saiki's episodes shared can't say which was
        assert set(stats.users["1"]["finished"]) == {"frieren s00e04|", "frieren s00e05|", "heat|1995"} == set(stats.users["2"]["progress"])
        for period in ("", "2026"):
            data = stats.server_wrapped(period)
            assert [e["key"] for e in data["top_movies"]] == ["heat|1995"] and {e["key"] for e in data["top_shows"]} == shows
        assert stats.wrapped(1)["seconds"] == 9600 and data["movies"] == {"heat|1995"}

        with open(os.path.join(tmp, "stats_titles.before-1.44.1.json"), encoding="utf-8") as f:
            assert "frieren 05|" in json.load(f)["info"]
        with mock.patch.object(stats, "save") as save:  # nothing left to move
            StatsCommands(mock.Mock(), mock.Mock(), stats)
        assert not save.called


def check_recently_viewed():
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(poster_grid.requests, "get", _Downloads()) as fake:
        stats_cog._downloads = fake
        stats_cog._grid_cache[:] = [None, None]
        path = os.path.join(tmp, "stats.json")
        stats = StatsService(path, excluded=[9])
        streamer, ann = {9: "Streamer"}, {1: "Ann"}
        heat = view_info(_leaf("Heat (1995) 1080p.mkv"))
        assert heat[1:] == ("Heat (1995)", None)

        # Only the excluded streamer in the room: played, not viewed
        for _ in range(20):
            assert stats.record_view(*heat, streamer, 30) is None
        assert stats.recent == [] and build_stats_embeds(stats)[1:] == []

        # A short drop-in doesn't count; 5 minutes does, and only real viewers are listed
        for _ in range(9):
            stats.record_view(*heat, {**streamer, **ann}, 30)
        assert stats.recently_viewed() == []
        entry = stats.record_view(*heat, {**streamer, **ann}, 30)
        assert [e["key"] for e in stats.recently_viewed()] == [heat[0]]
        assert entry["viewers"] == {"1": {"name": "Ann", "seconds": 300}}

        # Episodes of a season share one entry that shows the latest episode, newest first
        ep1 = view_info(_leaf("Show.Name.S02E03.1080p.mkv"))
        ep2 = view_info(_leaf("Show.Name.S02E04.1080p.mkv"))
        assert ep1[0] == ep2[0] and ep2[2] == "S02E04"
        for info in (ep1,) * 5 + (ep2,) * 5:
            stats.record_view(*info, {2: "Bob"}, 30)
        recent = stats.recently_viewed()
        assert [e["key"] for e in recent] == [ep1[0], heat[0]] and recent[0]["episode"] == "S02E04"

        # Rewatching moves a title back to the top, and the list survives a restart
        stats.record_view(*heat, ann, 30)
        stats.save()
        stats = StatsService(path, excluded=[9])
        assert [e["key"] for e in stats.recently_viewed()] == [heat[0], ep1[0]]

        # Past RECENT_KEEP, short drop-ins are dropped before anything viewed, oldest first,
        # but never the newest (it may still be playing)
        hops = [view_info(_leaf(f"Hop {i} (2000).mkv")) for i in range(25)]
        for info in hops:
            stats.record_view(*info, ann, 30)
        assert len(stats.recent) == RECENT_KEEP and stats.recent[0]["key"] == hops[-1][0]
        assert [e["key"] for e in stats.recently_viewed()] == [heat[0], ep1[0]]
        assert stats.recent[RECENT_KEEP - 3]["key"] == hops[-RECENT_KEEP + 2][0]
        stats.recent = [e for e in stats.recent if stats.is_viewed(e)]

        # One "Recently Watched" card: a line per title (linked when TMDB matched, the
        # parsed name when not) over one attached grid image
        stats.recent[0].update(title="Heat", url="https://www.themoviedb.org/movie/949", poster="https://image.tmdb.org/t/p/w500/heat.jpg")
        stats.recent[1]["poster"] = None
        stats.users = {"1": {"name": "Ann", "seconds": 60, "finished": [], "progress": {}}}
        message = asyncio.run(stats_cog.build_stats_message(stats))
        board, card = message["embeds"]
        assert board.title == "🏆 Watch Leaderboard" and card.title == "🎬 Recently Watched"
        first, second = card.description.split("\n**2.**")
        # Titles only: who watched and for how long is the leaderboard's job
        assert first == "**1.** [Heat](https://www.themoviedb.org/movie/949)", first
        assert second == " Show Name · S02E04", second
        assert card.image.url == "attachment://recently-watched.jpg"
        assert message["file"].filename == "recently-watched.jpg"
        grid = Image.open(message["file"].fp)
        assert grid.size == (2 * 200 + 3 * 6, 300 + 2 * 6)  # 2 titles: 2x1
        assert grid.getpixel((6 + 100, 6 + 150))[0] > 150  # Heat's (red) poster, first cell
        assert stats_cog._downloads.urls == ["https://image.tmdb.org/t/p/w342/heat.jpg"]  # smaller size

        # The grid follows STATS_POSTER_GRID_MAX: 9 titles at most by default, then 4 at 2
        for n in range(10):
            stats.record_view(*view_info(_leaf(f"Film {n} (20{n:02d}).mkv")), {4: "Di"}, 300)
            stats.recent[0]["poster"] = f"https://image.tmdb.org/t/p/w500/{n}.jpg"
        message = asyncio.run(stats_cog.build_stats_message(stats))
        assert message["embeds"][1].description.count("\n**") == 8
        assert Image.open(message["file"].fp).size == (3 * 200 + 4 * 6, 3 * 300 + 4 * 6)
        with mock.patch.object(Config, "STATS_POSTER_GRID_MAX", 2):
            message = asyncio.run(stats_cog.build_stats_message(stats))
        assert message["embeds"][1].description.count("\n**") == 3
        assert Image.open(message["file"].fp).size == (2 * 200 + 3 * 6, 2 * 300 + 3 * 6)

        # Same list again: served from the render cache, not drawn again
        with mock.patch.object(Config, "STATS_POSTER_GRID_MAX", 2), \
                mock.patch.object(poster_grid, "render", wraps=poster_grid.render) as render:
            asyncio.run(stats_cog.build_stats_message(stats))
        render.assert_not_called()

        # No Pillow, or the render breaks: Discord's 4-poster gallery instead
        with mock.patch.object(poster_grid, "render", side_effect=RuntimeError("boom")):
            stats_cog._grid_cache[:] = [None, None]
            embeds = build_stats_embeds(stats)
        assert len(embeds) == 5 and {e.url for e in embeds[1:]} == {"https://www.themoviedb.org/"}
        assert [e.image.url for e in embeds[1:]] == [f"https://image.tmdb.org/t/p/w500/{n}.jpg" for n in (9, 8, 7, 6)]
        del stats.recent[:10]

        # Excluding someone later hides them from past cards, along with their time;
        # a card nobody else watched drops off. The stored entries keep them.
        stats.record_view(*heat, {3: "Cy"}, 30)
        stats.excluded = {"9", "1"}
        recent = stats.recently_viewed()
        assert [e["key"] for e in recent] == [ep1[0]], recent
        assert "Heat" not in build_stats_embeds(stats)[1].description
        stats.excluded = {"9", "2"}
        assert stats.recently_viewed()[0]["viewers"] == {
            "1": {"name": "Ann", "seconds": 330}, "3": {"name": "Cy", "seconds": 30}}
        assert "2" in stats.recent[1]["viewers"]
        # Cy alone (30 s) isn't enough to keep Heat listed once Ann is excluded
        for _ in range(9):
            stats.record_view(*heat, {3: "Cy"}, 30)
        stats.excluded = {"9", "1"}
        assert [e["viewers"] for e in stats.recently_viewed()] == [
            {"3": {"name": "Cy", "seconds": 300}}, {"2": {"name": "Bob", "seconds": 300}}]

    # A 1.22.0 file (names only, one room total) loads with that total per viewer
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "stats.json")
        with open(os.path.join(tmp, "stats_recent.json"), "w", encoding="utf-8") as f:
            json.dump([{"key": "heat|1995", "name": "Heat", "seconds": 600, "last": 1,
                        "episode": None, "viewers": {"1": "Ann", "9": "Streamer"}}], f)
        stats = StatsService(path, excluded=[9])
        assert stats.recently_viewed()[0]["viewers"] == {"1": {"name": "Ann", "seconds": 600}}
        assert "seconds" not in stats.recent[0]

    # Posters use the Now Playing match: SxxEyy goes straight to TV, otherwise the better score wins
    assert tmdb_card(_tmdb(), _leaf("Heat (1995).mkv")) == {"poster": None}
    tmdb = _tmdb(movie=(_card("Heat", "m"), 90.0), tv=(_card("Show", "t"), 95.0))
    assert tmdb_card(tmdb, _leaf("Show.Name.S02E03.mkv"))["poster"] == "t"
    tmdb.get_movie_metadata.assert_not_called()
    assert tmdb.get_tv_metadata.call_args.args[:2] == ("Show Name", 2)
    # A special with no episode number: both are looked up, and TV wins only by over 10 points
    tmdb = _tmdb(movie=(_card("Heat", "m"), 80.0), tv=(_card("Show", "t"), 95.0))
    assert tmdb_card(tmdb, _leaf("Show.Name.Christmas.Special.mkv"))["poster"] == "t"
    assert tmdb.get_movie_metadata.call_count == tmdb.get_tv_metadata.call_count == 1
    # A close call goes to the movie (Hamilton 2020 vs the series "Agent Hamilton")
    close = _tmdb(movie=(_card("Hamilton", "m"), 90.0), tv=(_card("Agent Hamilton", "t"), 95.0))
    assert tmdb_card(close, _leaf("Hamilton (2020).mkv"))["poster"] == "m"
    movie_wins = _tmdb(movie=(_card("Heat", "m"), 95.0), tv=(_card("Heat", "t"), 40.0))
    assert tmdb_card(movie_wins, _leaf("Heat (1995).mkv"))["poster"] == "m"
    # No movie match at all falls back to a TV lookup by the title
    assert tmdb_card(_tmdb(tv=(_card("Heat", "t"), 10.0)), _leaf("Heat (1995).mkv"))["poster"] == "t"


class Room(discord.VoiceChannel):
    members = []

    def __init__(self, members):
        self.__dict__["members"] = members


def check_tick():
    """The 30s tick: the poster is looked up after 5 minutes, saved with the entry, and an
    empty result is retried an hour later, including for titles no longer playing."""
    with tempfile.TemporaryDirectory() as tmp:
        stats = StatsService(os.path.join(tmp, "stats.json"), excluded=[9])
        # A 1.22 entry whose lookup came back empty, before retries existed: no uri, no check time
        stats.recent.append({"key": "alien|1979", "name": "Alien (1979)", "episode": None, "last": 1,
                             "poster": None, "viewers": {"1": {"name": "Ann", "seconds": 600}}})
        people = [types.SimpleNamespace(id=i, display_name=n, bot=False) for i, n in ((9, "Streamer"), (1, "Ann"))]
        bot = types.SimpleNamespace(get_channel=lambda _id: Room(people))
        vlc = mock.Mock()
        vlc.get_status.return_value = ET.fromstring("<root><state>playing</state><time>60</time><length>6000</length></root>")
        playlist = ET.Element("node")
        playlist.append(_leaf("Heat (1995).mkv"))
        playlist[0].set("current", "current")
        vlc.get_playlist.return_value = playlist
        cog = StatsCommands(bot, vlc, stats, _tmdb())  # TMDB returns nothing at first
        clock = [1_000_000.0]

        def ticks(n):
            async def run():
                for _ in range(n):
                    await cog._track.coro(cog)
            with mock.patch.object(Config, "VOICE_JOIN_CHANNEL_ID", 1), \
                    mock.patch("src.cogs.stats.time.time", lambda: clock[0]):
                asyncio.run(run())

        def entry(key):
            return next(e for e in StatsService(stats.path).recent if e["key"] == key)

        # First tick retries the old empty entry by its name; one lookup a tick at most
        ticks(1)
        assert cog.tmdb.get_movie_metadata.call_args.args[:2] == ("Alien", 1979)
        assert entry("alien|1979")["poster"] is None and entry("alien|1979")["poster_checked"] == 1_000_000
        # The tick files its 30 seconds under an hour and a date
        ann = StatsService(stats.path).users["1"]
        assert sum(ann["hours"].values()) == sum(ann["days"].values()) == 30
        months = StatsService(stats.path).titles["seconds"]["1"]["heat|1995"]
        assert list(months.values()) == [30] and len(next(iter(months))) == len("2026-12")
        # Heat isn't viewed until 5 minutes in; then it's looked up once and comes back empty too
        ticks(8)
        assert cog.tmdb.get_movie_metadata.call_count == 1
        ticks(1)
        assert cog.tmdb.get_movie_metadata.call_count == 2 and entry("heat|1995")["poster"] is None
        assert entry("heat|1995")["uri"].endswith("Heat%20(1995).mkv")
        ticks(20)
        assert cog.tmdb.get_movie_metadata.call_count == 2  # no hammering inside the hour

        # An hour on, TMDB answers: one title per tick, newest first, then nothing left to do
        cog.tmdb = _tmdb(movie=(_card("Found", "https://p"), 90.0))
        clock[0] += 3600
        ticks(1)
        assert entry("heat|1995")["poster"] == "https://p" and entry("alien|1979")["poster"] is None
        ticks(3)
        assert entry("alien|1979")["poster"] == "https://p"
        assert cog.tmdb.get_movie_metadata.call_count == 2
        assert entry("heat|1995")["viewers"] == {"1": {"name": "Ann", "seconds": 1020}}

        # A lookup that raises counts as empty and still lets the tick save
        stats.recent[0].pop("poster")
        cog.tmdb.lookup_media_embed = mock.Mock(side_effect=RuntimeError("TMDB down"))
        ticks(1)
        assert entry("heat|1995")["poster"] is None and entry("heat|1995")["viewers"]["1"]["seconds"] == 1050


def check_history_poster_retry():
    """A failed /wrapped or /watched lookup is tried again after an hour, not on every use."""
    from src.cogs.stats import _fill_history_posters
    with tempfile.TemporaryDirectory() as tmp, mock.patch("src.cogs.stats.time.time") as clock:
        stats = StatsService(os.path.join(tmp, "s.json"))
        stats.record_view("heat|1995", "Heat (1995)", None, {1: "Ann"}, 600)
        tmdb = mock.Mock()
        tmdb.lookup_media_embed.return_value = (None, False)

        def fill(now, entries):
            clock.return_value = now
            asyncio.run(_fill_history_posters(stats, [1], entries(), tmdb))
            return tmdb.lookup_media_embed.call_count
        history = lambda: stats.user_history(1)
        recap = lambda: stats.wrapped(1)["top_movies"]
        stats.record({1: "Ann"}, "heat|1995", 0, 7200, 600)
        assert fill(1_000_000, history) == 1 and fill(1_000_060, history) == 1 and fill(1_000_060, recap) == 1
        tmdb.lookup_media_embed.return_value = (_card("Heat", "https://p"), True)
        assert fill(1_003_600, recap) == 2 and history()[0]["poster"] == recap()[0]["poster"] == "https://p"
        assert fill(1_010_000, history) == 2  # found: never looked up again


def check_poster_without_raqm():
    """Windows draws text without Raqm, where a character the fonts lack comes out as a box."""
    from PIL import Image, ImageDraw, ImageFont
    truetype, draw_text, drawn = ImageFont.truetype, ImageDraw.ImageDraw.text, []

    def basic(path, size):
        return truetype(path, size, layout_engine=ImageFont.Layout.BASIC)

    def text(self, xy, words, *args, **kwargs):
        drawn.append(words)
        return draw_text(self, xy, words, *args, **kwargs)

    def forget():
        wrapped_poster._font.cache_clear()
        wrapped_poster._has_glyph.cache_clear()
    forget()
    with mock.patch.object(ImageFont, "truetype", basic), mock.patch.object(ImageDraw.ImageDraw, "text", text), \
            mock.patch.object(wrapped_poster, "_download", return_value=Image.new("RGB", (78, 117))):
        wrapped_poster.render(
            "Everyone in", "After Hours Club", "Just one more episode.",
            [("Running time", "338 hours", "between 268 people"), ("Showtime", "4 AM", None), ("Co-starring", "A very long name that gets cut", "and Bo")],
            ["Drama, Comedy.", "206 movies."], "CtrlVee Wrapped, all time", "Movies", [("Your Mother Your Mother", 20160, "x")], {4: 60})
        boxes = {c for c in "".join(drawn) if not c.isspace() and not wrapped_poster._has_glyph(c)}
        odd_spaces = {c for c in "".join(drawn) if c.isspace() and c != " "}
    forget()
    assert drawn and not boxes and not odd_spaces, (boxes, odd_spaces)


def check_poster_grid():
    assert [poster_grid.grid_shape(n) for n in (1, 2, 3, 4, 5, 6, 7, 9, 16)] == [
        (1, 1), (2, 1), (2, 2), (2, 2), (3, 2), (3, 2), (3, 3), (3, 3), (4, 4)]
    with mock.patch.object(poster_grid.requests, "get", _Downloads()) as fake:
        poster_grid._posters.clear()
        tiles = [("A", "https://image.tmdb.org/t/p/w500/a.jpg"), ("B", None), ("C", "https://bad/c.jpg")]
        jpeg, complete = poster_grid.render(tiles)
        grid = Image.open(io.BytesIO(jpeg))
        assert grid.size == (2 * 200 + 3 * 6, 2 * 300 + 3 * 6) and not complete
        cell = lambda i: grid.getpixel((6 + (i % 2) * 206 + 100, 6 + (i // 2) * 306 + 200))
        near = lambda a, b: all(abs(x - y) <= 6 for x, y in zip(a, b))  # JPEG shifts colours slightly
        assert cell(0)[0] > 150  # A's poster
        assert near(cell(1), poster_grid.PLACEHOLDER) and near(cell(2), poster_grid.PLACEHOLDER)
        assert near(cell(3), poster_grid.BACKGROUND)  # empty 4th cell

        # Posters are cached between renders and pruned to the current grid
        poster_grid.render(tiles[:1] + [("D", "https://image.tmdb.org/t/p/w500/d.jpg")])
        assert len(fake.urls) == 3 and set(poster_grid._posters) == {
            "https://image.tmdb.org/t/p/w500/a.jpg", "https://image.tmdb.org/t/p/w500/d.jpg"}
        assert poster_grid.render(tiles[:1])[1] is True and len(fake.urls) == 3

        # Bytes that aren't an image become a grey tile and are dropped from the cache
        poster_grid._posters["https://image.tmdb.org/t/p/w500/a.jpg"] = b"not a jpeg"
        assert poster_grid.render(tiles[:1])[1] is False and not poster_grid._posters


def check_daily_announcement():
    from src.cogs.scheduler import PH_TZ

    # STATS_ANNOUNCE_TIME: HH:MM in PH time; empty, "off" or garbage turn it off
    for raw, expected in (("20:00", (20, 0)), ("07:30", (7, 30)), ("", None), ("off", None), ("8pm", None), ("25:00", None)):
        with mock.patch.object(Config, "STATS_ANNOUNCE_TIME", raw):
            when = stats_cog.announce_time()
        assert (when and (when.hour, when.minute)) == expected, (raw, when)
        assert when is None or when.tzinfo is PH_TZ

    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(poster_grid.requests, "get", _Downloads()):
        stats = StatsService(os.path.join(tmp, "stats.json"))
        sent = {}

        class Channel:
            def __init__(self, cid):
                self.cid = cid
                self.guild = types.SimpleNamespace(name="Movie Club")

            async def send(self, **kwargs):
                if self.cid == 2:
                    raise discord.HTTPException(types.SimpleNamespace(status=403, reason="Forbidden"), "no access")
                sent[self.cid] = kwargs
                log.append((self.cid, kwargs["content"][0]))

        def on(day, year=2026):
            # Pin "now" in the cog; 23:59 PH time so a UTC mix-up would show as the wrong day
            clock = mock.Mock(wraps=datetime)
            clock.now.side_effect = lambda tz: datetime(year, 12, day, 23, 59, tzinfo=tz)
            return mock.patch.object(stats_cog, "datetime", clock)

        log = []
        bot = types.SimpleNamespace(get_channel=lambda cid: Channel(cid))
        cog = StatsCommands(bot, mock.Mock(), stats)
        cog._announce.change_interval(time=stats_cog.announce_time())
        assert [(t.hour, t.minute) for t in cog._announce.time] == [(20, 0)]

        with mock.patch.object(Config, "get_announce_channel_ids", lambda: [1, 2, 3]):
            # Nothing watched yet: nothing posted
            asyncio.run(cog._announce.coro(cog))
            assert sent == {}

            # Each channel gets the leaderboard and the grid; one failing doesn't stop the rest
            stats.record({1: "Ann"}, None, 0, 0, 3600)
            stats.record_view(*view_info(_leaf("Heat (1995).mkv")), {1: "Ann"}, 300)
            stats.recent[0]["poster"] = "https://image.tmdb.org/t/p/w500/heat.jpg"
            stats_cog._grid_cache[:] = [None, None]
            with mock.patch.object(Config, "ENABLE_SLASH_COMMANDS", True), on(30):
                asyncio.run(cog._announce.coro(cog))
            assert log == [(1, "📊"), (3, "📊")]
            daily = dict(sent)
            log.clear()
            # December 31: the server recap follows the leaderboard
            with on(31):
                asyncio.run(cog._announce.coro(cog))
            assert log == [(1, "📊"), (1, "🎆"), (3, "📊"), (3, "🎆")]
            assert sent[1]["embed"].title == "🎁 Movie Club's CtrlVee Wrapped"
            assert "everything we've watched so far" in sent[1]["content"]
            # From 2027 it's that year's recap, and nothing if the year was empty
            log.clear()
            with on(31, 2027):
                asyncio.run(cog._announce.coro(cog))
                assert log == [(1, "📊"), (3, "📊")]
                stats.record({1: "Ann"}, None, 0, 0, 1800, datetime(2027, 6, 1, 20))
                asyncio.run(cog._announce.coro(cog))
            assert sent[1]["embed"].title == "🎁 Movie Club's CtrlVee Wrapped · 2027"
            assert sent[1]["embed"].description.startswith("**0.5 h**") and "in 2027" in sent[1]["content"]
            sent = daily
        assert sorted(sent) == [1, 3]
        assert sent[1]["content"].startswith("📊 **Daily watch stats**") and "`/stats`" in sent[1]["content"]
        assert [e.title for e in sent[3]["embeds"]] == ["🏆 Watch Leaderboard", "🎬 Recently Watched"]
        assert sent[1]["file"] is not sent[3]["file"]  # a discord.File can only be sent once

    with mock.patch.object(Config, "ENABLE_SLASH_COMMANDS", False), mock.patch.object(Config, "DISCORD_COMMAND_PREFIX", "?"):
        assert "`?stats`" in stats_cog._announce_text()



def check_history():
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(poster_grid.requests, "get", _Downloads()):
        path = os.path.join(tmp, "stats.json")
        # First load rebuilds history: the recent list (dated) on top, newest first, then
        # ladder-file titles it no longer holds. Finished ones are listed without minutes;
        # part-watched ones need 5 minutes; episodes of a season share a line.
        with open(os.path.join(tmp, "stats_recent.json"), "w", encoding="utf-8") as f:
            json.dump([
                {"key": "b|", "name": "B", "last": 2, "viewers": {"1": {"name": "Ann", "seconds": 600}}},
                {"key": "a|", "name": "A", "last": 1, "viewers": {"1": {"name": "Ann", "seconds": 600}}},
            ], f)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"1": {"name": "Ann", "seconds": 0, "finished": ["heat|1995", "the office s02e01|"],
                             "progress": {"a|": [0] * 20, "alien|1979": [0, 1], "the office s02e02|": [0] * 6,
                                          "speed racer|2008": [0] * 5}}}, f)
        stats = StatsService(path, excluded=[9])
        ann = stats.user_history(1)
        assert [(h["name"], h.get("episode"), h["seconds"], h["finished"]) for h in ann] == [
            ("B", None, 600, False), ("A", None, 600, False), ("Heat (1995)", None, 0, True),
            ("The Office", "S02E01", 360, False), ("Speed Racer (2008)", None, 300, False)]
        assert stats_cog._history_line(3, ann[2]) == "**3.** Heat (1995) ✅"
        assert stats_cog._history_line(1, ann[0]) == "**1.** B — 0.2 h · <t:2:d>"

        # Each viewer gets their own line; a drop-in under 5 minutes is hidden; a rewatch moves up
        heat = view_info(_leaf("Heat (1995).mkv"))
        stats.record_view(*heat, {1: "Ann", 2: "Bob", 9: "Streamer"}, 300)
        stats.record_view(*view_info(_leaf("Alien (1979).mkv")), {2: "Bob"}, 60)
        assert [h["name"] for h in stats.user_history(1)][:3] == ["Heat (1995)", "B", "A"]
        assert [h["name"] for h in stats.user_history(2)] == ["Heat (1995)"]
        assert stats.user_history(9) == [] and "9" not in stats.history

        # History survives a restart (no second rebuild) and is capped
        stats.save()
        stats = StatsService(path)
        assert stats.user_history(1)[0]["seconds"] == 300
        for n in range(105):
            stats.record_view(f"k{n}|", f"T{n}", None, {3: "Cy"}, 300)
        assert len(stats.history["3"]) == 100 and stats.history["3"][0]["key"] == "k104|"

        # /history: the full list, 10 a page with buttons, no grid
        cy = types.SimpleNamespace(id=3, display_name="Cy")
        async def history(user):  # a discord View needs a running event loop, as in the bot
            return stats_cog.build_history_message(stats, user)
        message = asyncio.run(history(cy))
        embed, view = message["embed"], message["view"]
        assert set(message) == {"embed", "view"} and embed.title == "📜 Cy's Watch History"
        assert embed.description.startswith("**1.** T104 — 0.1 h") and embed.description.count("\n") == 9
        assert embed.footer.text.startswith("Page 1/10 · 100 titles") and view.prev.disabled and not view.next.disabled
        assert stats_cog.history_embed("Cy", view.entries, 9).description.startswith("**91.** T14")

        # /watched: the latest 16 over a 4x4 grid; posters looked up once, for those only
        lookups = []
        def card(tmdb, item):
            lookups.append(item["name"])
            return {"title": item["name"].upper(), "poster": "https://image.tmdb.org/t/p/w500/x.jpg"}
        with mock.patch.object(stats_cog, "tmdb_card", card):
            message = asyncio.run(stats_cog.build_watched_message(stats, cy, mock.Mock()))
            assert len(lookups) == 16 and lookups[0] == "T104"
            asyncio.run(stats_cog.build_watched_message(stats, cy, mock.Mock()))
            assert len(lookups) == 16
            # A rebuilt TV line has no uri, so its episode goes along to the lookup
            asyncio.run(stats_cog.build_watched_message(stats, types.SimpleNamespace(id=1, display_name="Ann"), mock.Mock()))
            assert "The Office S02E01" in lookups
        embed = message["embed"]
        assert embed.title == "🎬 Recently Watched by Cy" and embed.description.count("\n") == 15
        assert embed.description.startswith("**1.** T104") and message["file"].filename == "watched.jpg"
        assert Image.open(message["file"].fp).size == (4 * 200 + 5 * 6, 4 * 300 + 5 * 6)

        # Nobody's watched anything: short cards, no buttons or image
        eve = types.SimpleNamespace(id=5, display_name="Eve")
        assert set(asyncio.run(history(eve))) == {"embed"}
        assert asyncio.run(stats_cog.build_watched_message(stats, eve))["embed"].description == "Nothing watched yet."

    # /wrapped: all-time numbers, without channel-hops or excluded accounts
    with tempfile.TemporaryDirectory() as tmp:
        stats = StatsService(os.path.join(tmp, "stats.json"), excluded=[9])
        def person(name, seconds, finished, progress):
            return {"name": name, "seconds": seconds, "finished": finished, "progress": progress}
        stats.users = {
            "1": person("Ann", 7200, ["heat|1995", "alien|1979"], {
                "seven|1995": list(range(5)), "hop|2020": [0], "the office s02e03|": list(range(9))}),
            "2": person("B_b", 9000, ["heat|1995"], {"seven|1995": list(range(6)), "hop|2020": list(range(9))}),
            "3": person("Cy", 60, ["alien|1979"], {}),
            "9": person("Streamer", 99999, ["heat|1995", "alien|1979"], {"seven|1995": list(range(9))}),
        }
        stats.history = {"1": [
            {"key": "tv|the office|2", "name": "The Office", "episode": "S02E03", "seconds": 540},
            {"key": "seven|1995", "name": "Seven (1995)", "seconds": 300},
            {"key": "heat|1995", "name": "Heat (1995)", "seconds": 6000},
            {"key": "alien|1979", "name": "Alien (1979)", "seconds": 0, "seen": True},
        ]}
        stats._seed_titles()
        data = stats.wrapped(1)
        assert (data["rank"], data["watchers"], data["finished"], data["unfinished"]) == (2, 3, 2, 2)
        assert data["movies"] == {"heat|1995", "alien|1979", "seven|1995"} and data["episodes"] == 1
        assert data["decades"] == {1990: 2, 1970: 1} and data["twin"] == ("B_b", 2)
        assert [h["key"] for h in data["top_movies"]] == ["heat|1995", "seven|1995"]
        assert [h["key"] for h in data["top_shows"]] == ["tv|the office|2"]
        assert stats.wrapped(9) is None and stats.wrapped(404) is None

        genres = GenreService(path=os.path.join(tmp, "genres.json"))
        genres.tmdb_cache = {"heat|1995": {"genres": ["Crime"]}, "seven|1995": {"genres": ["Crime", "Mystery"]}}
        ann = types.SimpleNamespace(id=1, display_name="Ann")
        embed = asyncio.run(stats_cog.build_wrapped_message(stats, ann, None, genres))["embed"]
        fields = {f.name: f.value for f in embed.fields}
        assert "**1.** Heat (1995) — 1.7 h" in embed.description
        assert "**📺 Top TV shows**\n**1.** The Office · S02 — 0.1 h" in embed.description  # the season, not one episode
        assert fields["🎭 Top genres"] == "Crime (2)\nMystery (1)"
        assert fields["👯 Watch twin"] == "B\\_b\n2 titles in common"
        assert "🌙 Peak hour" not in fields  # nothing recorded by hour yet

        # By hour and day: 11 PM and past midnight are two days; a gap ends the streak
        for day, hour, seconds in ((24, 23, 600), (25, 0, 900), (26, 23, 600), (28, 12, 300), (29, 12, 60)):
            stats.record({1: "Ann"}, None, 0, 0, seconds, datetime(2026, 12, day, hour))
        stats.record({2: "B_b", 9: "Streamer"}, None, 0, 0, 1800, datetime(2026, 12, 28, 12))
        stats.save()
        stats = StatsService(stats.path, excluded=[9])  # survives a restart
        embed = asyncio.run(stats_cog.build_wrapped_message(stats, ann))["embed"]
        fields = {f.name: f.value for f in embed.fields}
        assert fields["🌙 Peak hour"] == "11 PM to 12 AM (PH time)"
        assert fields["🔥 Biggest day"] == "Fri, Dec 25, 2026\n0.2 h"
        assert fields["📆 Longest streak"] == "3 days in a row"
        assert embed.footer.text.endswith("since Dec 24, 2026")

        # /server-wrapped: times add up per person, titles count once, the streamer is left out
        stats.history["2"] = [{"key": "seven|1995", "name": "Seven (1995)", "seconds": 7200, "poster": "p"}]
        stats._seed_titles()
        data = stats.server_wrapped()
        assert data["seconds"] == 7200 + 2460 + 9000 + 1800 + 60 and data["watchers"] == 3
        assert (data["finished"], data["unfinished"], len(data["movies"])) == (2, 3, 4)
        assert data["top_movies"][0]["key"] == "seven|1995" and data["top_movies"][0]["seconds"] == 7500
        assert data["top_movies"][0]["poster"] == "p" and data["duo"] == ("B_b", "Ann", 2)
        assert data["hours"][12] == 300 + 60 + 1800
        data["top_movies"][0]["seconds"] = 0  # a copy: the stored history mustn't change
        assert stats.history["2"][0]["seconds"] == 7200
        lookups = []
        with mock.patch.object(stats_cog, "tmdb_card", lambda tmdb, item: lookups.append(item) or {"poster": None}), \
                mock.patch.object(stats_cog, "_with_grid", mock.AsyncMock(side_effect=lambda card, *_: {"embed": card})):
            embed = asyncio.run(stats_cog.build_server_wrapped_message(stats, "Movie_Club", mock.Mock(), genres))["embed"]
        assert len(lookups) == 2 and stats.titles["info"]["heat|1995"]["poster"] is None
        assert embed.title == "🎁 Movie\\_Club's CtrlVee Wrapped" and "watched by 3 people" in embed.description
        fields = {f.name: f.value for f in embed.fields}
        assert fields["🏆 Top watchers"].startswith("1. B\\_b — 3.0 h\n2. Ann")
        assert StatsService(os.path.join(tmp, "none.json")).server_wrapped() is None

        # Time in the room together, both ways, never with the streamer
        assert stats.wrapped(1)["buddy"] is None and stats.server_wrapped()["buddies"] is None
        stats.record({1: "Ann", 3: "Cy", 9: "Streamer"}, None, 0, 0, 3600)
        stats.record({1: "Ann", 2: "B_b", 9: "Streamer"}, None, 0, 0, 1800)
        assert stats.wrapped(1)["buddy"] == ("Cy", 3600) and stats.wrapped(2)["buddy"] == ("Ann", 1800)
        assert set(stats.server_wrapped()["buddies"]) == {"Ann", "Cy", 3600}

        # Lifetime hours outlive the 100-title history, by month, and keep a poster once found
        for month in (11, 12):
            stats.record_view("old|2001", "Old (2001)", None, {3: "Cy"}, 4000, datetime(2026, month, 1))
        stats.set_history_poster(3, "old|2001", {"title": "Old", "poster": "p"})
        for n in range(HISTORY_KEEP):
            stats.record_view(f"n{n}|", f"N{n}", None, {3: "Cy"}, 300)
        stats.record_view("old|2001", "Old (2001)", None, {2: "B_b"}, 30)
        stats.set_history_poster(2, "old|2001", {"poster": None})
        stats.save()
        stats = StatsService(stats.path, excluded=[9])
        assert all(h["key"] != "old|2001" for h in stats.history["3"])
        assert stats.titles["seconds"]["3"]["old|2001"] == {"2026-11": 4000, "2026-12": 4000}
        first = stats.wrapped(3)["top_movies"][0]
        assert (first["key"], first["seconds"], first["title"], first["poster"]) == ("old|2001", 8000, "Old", "p")

        # Periods: only what's dated inside them; undated time (above) is all-time only
        stats = StatsService(os.path.join(tmp, "period.json"), excluded=[9])
        jan, dec = datetime(2027, 1, 5, 20), datetime(2026, 12, 31, 21)
        room = {1: "Ann", 2: "Bob", 9: "Streamer"}
        for viewers, view, when in (
            (room, ("heat|1995", "Heat (1995)", None), dec), ({1: "Ann"}, ("tv|the office|2", "The Office", "S02E03"), dec),
            ({2: "Bob"}, ("alien|1979", "Alien (1979)", None), jan), ({2: "Bob"}, ("alien|1979", "Alien (1979)", None), jan),
            ({1: "Ann"}, ("heat|1995", "Heat (1995)", None), jan),
        ):
            ladder_key = "the office s02e03|" if view[0].startswith("tv|") else view[0]
            stats.record(viewers, ladder_key, 0, 60, 3600, when)  # a 1-minute title finishes at once
            stats.record_view(*view, viewers, 3600, when)
        stats.users["1"].setdefault("hours", {})["3"] = 99999  # 1.36 and 1.37.0 slots, without a month
        stats.users["1"]["with"]["2"] = 60
        stats.users["1"]["seconds"] += 500000
        stats.save()
        stats = StatsService(stats.path, excluded=[9])
        december = stats.wrapped(1, "2026-12")
        assert december == stats.wrapped(1, "2026")
        assert (december["seconds"], december["rank"], december["watchers"]) == (7200, 1, 2)
        assert (december["movies"], december["shows"], december["finished"]) == ({"heat|1995"}, 1, 2)
        assert december["hours"] == {21: 7200} and december["decades"] == {1990: 1}
        assert december["twin"] == ("Bob", 1) and december["buddy"] == ("Bob", 3600)
        january = stats.wrapped(1, "2027-01")
        assert (january["seconds"], january["rank"], january["finished"]) == (3600, 2, 0)  # Heat was finished in December
        assert january["twin"] is None and january["buddy"] is None
        assert stats.wrapped(1, "2025") is None and stats.wrapped(9, "2026") is None
        assert stats.wrapped(1)["buddy"] == ("Bob", 3660) and stats.wrapped(1)["hours"][3] == 99999
        server = stats.server_wrapped("2027")
        assert server["leaders"] == [("Bob", 7200), ("Ann", 3600)] and server["seconds"] == 10800
        assert [t["key"] for t in server["top_movies"]] == ["alien|1979", "heat|1995"]

        embed = asyncio.run(stats_cog.build_wrapped_message(stats, ann, period="2026-12"))["embed"]
        fields = {f.name: f.value for f in embed.fields}
        assert embed.title == "🎁 Ann's CtrlVee Wrapped · December 2026"
        assert fields["🎬 Titles"] == "1 movie, 1 show\n2 finished"
        assert embed.footer.text == "December 2026 · recorded since Dec 31, 2026"
        embed = asyncio.run(stats_cog.build_server_wrapped_message(stats, "Club", period="2027"))["embed"]
        assert embed.title.endswith("· 2027") and embed.footer.text == "2027"
        embed = asyncio.run(stats_cog.build_wrapped_message(stats, ann, period="2025-02"))["embed"]
        assert embed.description == "Nothing recorded for February 2025."

        # With posters both recaps are an image, with links under it instead of the fields
        stats.set_history_poster(1, "heat|1995", {"title": "Heat", "url": "https://t/heat", "poster": "https://image.tmdb.org/t/p/w500/heat.jpg"})
        real_render, calls = wrapped_poster.render, []
        def render(*args):
            calls.append(args)
            return real_render(*args)
        star = types.SimpleNamespace(id=1, display_name="日本 🎬", name="ann.b")
        with mock.patch.object(wrapped_poster.requests, "get", _Downloads()), mock.patch.object(wrapped_poster, "render", render):
            message = asyncio.run(stats_cog.build_wrapped_message(stats, star, period="2026-12"))
            # Ann's one show has no poster to draw, so its list goes out alone
            assert len(calls) == 2 and len(message["files"]) == 1 and message["embeds"][1].image.url is None
            stats.set_history_poster(1, "tv|the office|2", {"title": "The Office", "poster": "https://image.tmdb.org/t/p/w500/office.jpg"})
            calls.clear()
            message = asyncio.run(stats_cog.build_wrapped_message(stats, star, period="2026-12"))
            assert [Image.open(f.fp).size for f in message["files"]] == [(1080, 1600)] * 2
            main, tv = sorted(calls, key=lambda c: c[1] == "On TV")  # drawn at the same time, in either order
            assert main[:3] == ("ann.b in", "December 2026", "") and tv[:2] == ("ann.b in December 2026", "On TV")
            assert ("Co-starring", "Bob", "1.0 hours on the same couch") in main[3]
            assert tv[3] == [("Running time", "1.0 hours", "1 season of 1 show"), ("Most watched", "The Office", "S02, 1.0 hours")]
            assert (main[6], [t[0] for t in main[7]]) == ("Movies", ["Heat"])
            assert (tv[6], [t[0] for t in tv[7]]) == ("TV shows", ["The Office S02"])
            first, second = message["embeds"]
            assert first.description.startswith("**🎬 Top movies**\n**1.** [Heat](https://t/heat)") and not first.fields
            assert "Office" not in first.description and second.description.startswith("**📺 Top TV shows**\n**1.** The Office · S02")
            assert [e.image.url for e in (first, second)] == [f"attachment://{f.filename}" for f in message["files"]]
            assert "December 2026" in message["files"][0].description
            asyncio.run(stats_cog.build_wrapped_message(stats, star))
            assert ("ann.b is", stats_cog._persona(stats.wrapped(1))[1]) in [c[:2] for c in calls]
            message = asyncio.run(stats_cog.build_server_wrapped_message(stats, "Club 🍿"))
            assert ("Everyone in", "Club") in [c[:2] for c in calls]
            assert ("Biggest fan", "Ann", "1.0 hours of TV") in next(c for c in calls if c[:2] == ("Club", "On TV"))[3]
            assert [[f.name for f in e.fields] for e in message["embeds"]] == [["🏆 Top watchers"], []]
            # Movies only, or shows only: a single poster
            for kind, heading in (("tv|", "Movies"), ("heat", "TV shows")):
                kept = {u: {k: m for k, m in t.items() if not k.startswith(kind)} for u, t in stats.titles["seconds"].items()}
                calls.clear()
                with mock.patch.dict(stats.titles, seconds=kept):
                    message = asyncio.run(stats_cog.build_wrapped_message(stats, star, period="2026-12"))
                assert len(message["embeds"]) == len(message["files"]) == 1 and [c[6] for c in calls] == [heading]
            # Someone else who saw the same season
            stats.record_view("tv|the office|2", "The Office", "S02E03", {2: "Bob"}, 600, dec)
            assert stats.wrapped(1, "2026-12")["tv_twin"] == ("Bob", 1) and stats.server_wrapped()["tv_fan"] == ("Ann", 3600)
            assert (stats.server_wrapped()["tv_seconds"], stats.server_wrapped()["seasons"]) == (4200, 1)
        # No poster loads, or drawing breaks: the regular card
        for broken in (mock.patch.object(wrapped_poster, "_download", return_value=None),
                       mock.patch.object(wrapped_poster, "render", side_effect=RuntimeError("boom"))):
            with broken, mock.patch.object(wrapped_poster.requests, "get", _Downloads()):
                message = asyncio.run(stats_cog.build_wrapped_message(stats, ann))
            assert "Top movies" in message["embed"].description and message["embed"].fields

        # Strips fill the poster and follow the hours, but stay wide enough to label
        for seconds in ([5], [9, 1], [100, 1, 1, 1, 1], [40, 30, 20, 9, 3], [1] * 5):
            widths = wrapped_poster.strip_widths(seconds)
            assert sum(widths) == 1080 - 6 * (len(seconds) - 1) and min(widths) >= 172, widths
            assert widths == sorted(widths, reverse=True) or len(set(seconds)) == 1
        for text, expected in (("Zoë 🎬 Bell", "Zoë Bell"), ("𝓐𝓷𝓷", "Ann"), ("日本", "x"), ("🎬!", "x"), ("", "x"), (None, "x"),
                               ("S✧. *:･ﾟ", "S"), ("Ranma½", "Ranma½"), ("AT&T", "AT&T"), ("Who?", "Who?")):
            assert wrapped_poster.printable(text, "x") == expected, text
        assert [wrapped_poster.hours_text(s) for s in (35819, 35820, 36000)] == ["9.9", "10", "10"]
        # One font for every line of a title, and the longest line fits
        draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        for name in ("After Hours Club", "2026", "The Saturday Night Movie Club", "Supercalifragilistic", "W" * 25):
            rows = wrapped_poster._title_rows(name)
            font, tracking = wrapped_poster._title_font(draw, rows)
            assert all(draw.textlength(row, font) - (len(row) - 1) * font.size * tracking <= 1080 - 2 * 56 for row in rows), name
        assert wrapped_poster._title_rows("After Hours Club") == ["After Hours", "Club"]
        assert wrapped_poster._title_rows("The Binge-Watcher") == ["The Binge-", "Watcher"]
        # Every style has its color, so renaming one can't silently lose it
        source = open(stats_cog.__file__, encoding="utf-8").read()
        assert all(f'"{style}"' in source for style in wrapped_poster.INKS) and len(wrapped_poster.INKS) == 7

        clock = mock.Mock(wraps=datetime)
        clock.now.side_effect = lambda tz: datetime(2027, 1, 31, 12, tzinfo=tz)
        with mock.patch.object(stats_cog, "datetime", clock):
            for text, period in ((None, ""), ("All time", ""), ("This month", "2027-01"), ("last  month", "2026-12"),
                                 ("this year", "2027"), ("Last year", "2026"), ("2026", "2026"), ("2026-3", "2026-03")):
                assert stats_cog.parse_period(text) == period, text
            assert all(stats_cog.parse_period(c) is not None for c in stats_cog.PERIOD_CHOICES)
            for text in ("bob", "2026-13", "20", "2026-12-24", "abcd"):
                try:
                    stats_cog.parse_period(text)
                except ValueError:
                    continue
                raise AssertionError(text)

        eve = types.SimpleNamespace(id=5, display_name="Eve")
        assert asyncio.run(stats_cog.build_wrapped_message(stats, eve))["embed"].description == "Nothing watched yet."

if __name__ == "__main__":
    main()
