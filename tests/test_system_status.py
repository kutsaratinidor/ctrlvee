"""Runnable self-check for /system status host numbers and the dashboard status page.

Run from the repo root:  python tests/test_system_status.py
"""
import asyncio
import logging
import os
import sys
import time
import types
from unittest import mock

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.services import status_server  # noqa: E402
from src.utils import system_status  # noqa: E402
from src.utils.system_status import format_duration, host_lines, host_stats  # noqa: E402


def check_host():
    assert format_duration(30) == "0m" and format_duration(3720) == "1h 2m"
    assert format_duration(3 * 86400 + 4 * 3600) == "3d 4h"

    fake = types.SimpleNamespace(
        cpu_percent=mock.Mock(return_value=37.4),
        cpu_count=lambda: 8,
        getloadavg=lambda: (1.5, 1.25, 1.0),
        virtual_memory=lambda: types.SimpleNamespace(total=16 * 1024 ** 3, available=8 * 1024 ** 3),
        boot_time=lambda: time.time() - 93784,
        Process=lambda: types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=150 * 1024 ** 2)),
    )
    with mock.patch.object(system_status, "psutil", fake):
        stats = host_stats()
    assert stats["cpu_pct"] == 37 and stats["load"] == [1.5, 1.25, 1.0] and stats["bot_mem_mb"] == 150
    lines = host_lines(stats)
    assert lines[:3] == ["CPU: 37% (8 cores)", "Load: 1.50 / 1.25 / 1.00", "Memory: 8.0 of 16.0 GB used"]
    assert lines[3].startswith("Disk: ") and lines[4:] == ["Host up: 1d 2h", "Bot memory: 150 MB"]
    # CPU is measured over a span, not the meaningless first instant reading
    assert fake.cpu_percent.call_args.kwargs["interval"] > 0

    # Windows with performance counters disabled: no load average, everything else still there
    def broken():
        raise RuntimeError("PdhAddEnglishCounterW failed. Performance counters may be disabled.")
    fake.getloadavg = broken
    with mock.patch.object(system_status, "psutil", fake):
        stats = host_stats()
    assert stats["load"] is None and stats["cpu_pct"] == 37
    assert host_lines(stats)[:2] == ["CPU: 37% (8 cores)", "Memory: 8.0 of 16.0 GB used"]


def check_recent_errors():
    handler = status_server.RecentErrors(keep=2)
    log = logging.getLogger("test.status")
    log.addHandler(handler)
    log.info("not kept")
    log.warning("first")
    log.error("GET https://api.themoviedb.org/3/movie?api_key=abc123&query=heat failed, token=xyz")
    log.error("third")
    latest = handler.latest()
    assert [r["message"] for r in latest] == [
        "third", "GET https://api.themoviedb.org/3/movie?api_key=***&query=heat failed, token=***"]
    assert latest[0]["level"] == "ERROR" and latest[0]["logger"] == "test.status"
    log.removeHandler(handler)


async def check_server():
    calls = []

    async def collect():
        calls.append(1)
        return {"bot": {"version": "x"}}

    runner = await status_server.start(collect, 0, "s3cret", host="127.0.0.1")
    port = runner.addresses[0][1]
    url = f"http://127.0.0.1:{port}/status"
    try:
        async with aiohttp.ClientSession() as http:
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "s3cret"}):
                async with http.get(url, headers=headers) as r:
                    assert r.status == 401, headers
            assert calls == []  # nothing is collected for a refused request
            async with http.get(url, headers={"Authorization": "Bearer s3cret"}) as r:
                assert r.status == 200 and await r.json() == {"bot": {"version": "x"}}
            async with http.post(url, headers={"Authorization": "Bearer s3cret"}) as r:
                assert r.status == 405  # read-only
            async with http.post(f"http://127.0.0.1:{port}/actions/upgrade",
                                 headers={"Authorization": "Bearer s3cret"}) as r:
                assert r.status in (404, 405)  # no actions without a control token
    finally:
        await runner.cleanup()


async def check_actions():
    ran, gate = [], asyncio.Event()

    async def cleanup():
        ran.append("cleanup")
        return {"removed": 2}

    async def slow():
        ran.append("slow")
        await gate.wait()
        return {"done": True}

    async def broken():
        raise RuntimeError("boom")

    runner = await status_server.start(
        lambda: None, 0, "read", host="127.0.0.1",
        actions={"cleanup-playlist": cleanup, "slow": slow, "broken": broken}, control_token="ctrl",
    )
    base = f"http://127.0.0.1:{runner.addresses[0][1]}/actions/"
    ctrl = {"Authorization": "Bearer ctrl"}
    try:
        async with aiohttp.ClientSession() as http:
            # The read token can't run actions, nor can a missing or wrong one
            for headers in ({}, {"Authorization": "Bearer read"}, {"Authorization": "Bearer wrong"}):
                async with http.post(base + "cleanup-playlist", headers=headers) as r:
                    assert r.status == 401, headers
            assert ran == []
            async with http.get(base + "cleanup-playlist", headers=ctrl) as r:
                assert r.status == 405  # actions are POST only
            async with http.post(base + "cleanup-playlist", headers=ctrl) as r:
                assert r.status == 200 and await r.json() == {"removed": 2}
            async with http.post(base + "nope", headers=ctrl) as r:
                assert r.status == 404
            async with http.post(base + "broken", headers=ctrl) as r:
                assert r.status == 500 and await r.json() == {"error": "broken failed"}
            # One run at a time: a second request while it runs is refused
            first = asyncio.ensure_future(http.post(base + "slow", headers=ctrl))
            while "slow" not in ran:
                await asyncio.sleep(0.01)
            async with http.post(base + "slow", headers=ctrl) as r:
                assert r.status == 409
            gate.set()
            async with await first as r:
                assert r.status == 200 and await r.json() == {"done": True}
            assert ran == ["cleanup", "slow"]
    finally:
        await runner.cleanup()


def check_now_playing_details():
    """The status page's now_playing carries TMDB details, looked up once per file."""
    import xml.etree.ElementTree as ET
    import discord

    # bot.py reads .env at import and exits on config errors; keep this run self-contained
    os.environ.update(WATCH_FOLDERS="", WATCH_FOLDERS_FILE="", ENABLE_VOICE_JOIN="false")
    os.environ.setdefault("DISCORD_TOKEN", "test")
    import bot
    from src.cogs.scheduler import embed_info

    embed = discord.Embed(title="Heat", url="https://www.themoviedb.org/movie/949", description="A thief and a cop.")
    for name, value in (("Release Date", "1995-12-15"), ("Runtime", "170 minutes"), ("Rating", "⭐ 7.9/10"), ("Genre", "Crime, Drama")):
        embed.add_field(name=name, value=value)
    embed.set_thumbnail(url="https://image.tmdb.org/t/p/w500/heat.jpg")
    info = embed_info(embed)
    assert info == {"title": "Heat", "url": "https://www.themoviedb.org/movie/949", "poster": "https://image.tmdb.org/t/p/w500/heat.jpg",
                    "rating": "⭐ 7.9/10", "genre": "Crime, Drama", "overview": "A thief and a cop.",
                    "release": "1995-12-15", "runtime": "170 minutes"}
    tv = discord.Embed(title="The Office").add_field(name="First Air Date", value="2005-03-24")
    assert embed_info(tv)["release"] == "2005-03-24" and embed_info(tv)["overview"] is None
    assert embed_info(None) == {}

    # Some VLC builds send decimals (volume 302.0 broke the page on two nodes)
    status = ET.fromstring("<root><state>playing</state><time>60</time><length>600</length><volume>302.0</volume></root>")
    playlist = ET.fromstring('<node><leaf name="Heat (1995).mkv" uri="file:///m/Heat%20(1995).mkv" current="current"/></node>')
    lookup = mock.Mock(return_value=(embed, True))
    bot._now_playing_tmdb[:] = [None, {}]
    with mock.patch.object(bot.vlc, "get_status", lambda: status), \
         mock.patch.object(bot.vlc, "get_playlist", lambda: playlist), \
         mock.patch.object(bot.tmdb_service, "lookup_media_embed", lookup), \
         mock.patch.object(bot.Config, "TMDB_API_KEY", "key"), \
         mock.patch.object(bot, "host_stats", lambda: {}):
        first = asyncio.run(bot._collect_status())
        asyncio.run(bot._collect_status())
        assert first["now_playing"]["tmdb"] == info and first["now_playing"]["title"] == "Heat (1995)"
        assert (first["now_playing"]["volume"], first["now_playing"]["position_s"]) == (302, 60)
        # Without the playback cog loaded, the file name from the uri is what's looked up
        assert lookup.call_count == 1 and lookup.call_args.args == ("file:///m/Heat (1995).mkv", "file:///m/Heat%20(1995).mkv")

        # The voice room leaves out bots and STATS_EXCLUDED_USER_IDS (the streaming account)
        room = mock.Mock(spec=discord.VoiceChannel)
        room.name, room.guild = "Cinema", types.SimpleNamespace(name="Movie Night")
        room.members = [types.SimpleNamespace(id=1, display_name="Ann", bot=False),
                        types.SimpleNamespace(id=9, display_name="Streamer", bot=False),
                        types.SimpleNamespace(id=5, display_name="CtrlVee", bot=True)]
        with mock.patch.object(bot.bot, "get_channel", lambda cid: room), \
             mock.patch.object(bot.Config, "STATS_EXCLUDED_USER_IDS", [9]):
            assert asyncio.run(bot._collect_status())["voice_room"] == {"channel": "Cinema", "watchers": ["Ann"]}

        # Another file: looked up again; no match: no tmdb block
        playlist.find("leaf").set("uri", "file:///m/Unknown.mkv")
        lookup.return_value = (None, False)
        assert "tmdb" not in asyncio.run(bot._collect_status())["now_playing"] and lookup.call_count == 2

        # No TMDB key: no lookups at all
        playlist.find("leaf").set("uri", "file:///m/Other.mkv")
        with mock.patch.object(bot.Config, "TMDB_API_KEY", ""):
            assert "tmdb" not in asyncio.run(bot._collect_status())["now_playing"] and lookup.call_count == 2


def check_bot_actions():
    """The two actions bot.py serves: cleanup reports what it removed; upgrade closes the
    bot only when new code landed, and only after answering."""
    from unittest import mock
    import bot

    removed = {"removed": 2, "items": [{"name": "Heat.1995.1080p.BluRay.x264.mkv"}, {}]}
    with mock.patch.object(bot.vlc, "remove_missing_playlist_items", lambda: removed):
        assert asyncio.run(bot._action_cleanup_playlist()) == {"removed": 2, "items": ["Heat (1995)", "<unknown>"]}

    async def upgrade(restart):
        close = mock.AsyncMock()
        with mock.patch.object(bot, "pull_update", mock.AsyncMock(return_value=(restart, "msg"))), \
             mock.patch.object(bot.bot, "close", close), mock.patch.object(bot.asyncio, "sleep", mock.AsyncMock()):
            result = await bot._action_upgrade()
            assert not close.called  # the reply goes out first
            if restart:
                await bot._upgrade_close_task
        return result, close.called

    result, closed = asyncio.run(upgrade(True))
    assert closed and result == {"restarting": True, "running_version": bot.__version__, "message": "msg"}
    result, closed = asyncio.run(upgrade(False))
    assert not closed and result["restarting"] is False


def main():
    check_host()
    check_recent_errors()
    asyncio.run(check_server())
    asyncio.run(check_actions())
    check_now_playing_details()
    check_bot_actions()
    print("ok", host_lines(host_stats()))  # real numbers on this machine


if __name__ == "__main__":
    main()
