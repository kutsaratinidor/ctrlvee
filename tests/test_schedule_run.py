"""Runnable self-check for starting due schedules: retries, the 15-minute limit and messages.

Run from the repo root:  python tests/test_schedule_run.py
"""
import asyncio
import os
import sys
import tempfile
import types
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.cogs import scheduler as sc  # noqa: E402

URI = "file:///movies/Heat%20(1995).mkv"


def _playlist(current=False):
    extra = ' current="current"' if current else ""
    return ET.fromstring(f'<node><leaf id="5" name="Heat (1995).mkv" uri="{URI}"{extra}/></node>')


def _cog(late=1):
    """A scheduler with one schedule due `late` seconds ago, a VLC that's down, and the messages sent."""
    sent, played = [], []

    async def send(msg):
        sent.append(msg)
    vlc = types.SimpleNamespace(
        playlist=None, answers=False, state="stopped",
        _uri_to_path=lambda uri: uri, _file_exists_robust=lambda path: True,
    )
    vlc.get_playlist = lambda: vlc.playlist
    vlc.get_status = lambda: ET.fromstring(f"<root><state>{vlc.state}</state></root>")
    vlc.play_item = lambda item_id: played.append(item_id) or (ET.Element("root") if vlc.answers else None)
    cog = sc.Scheduler.__new__(sc.Scheduler)
    cog.bot = types.SimpleNamespace(get_channel=lambda i: types.SimpleNamespace(send=send), get_cog=lambda name: None)
    cog.vlc, cog.pre_announce_sent = vlc, set()
    cog.scheduled = [{"number": 1, "title": "Heat", "uri": URI, "channel": 9,
                      "dt": datetime.now(sc.PH_TZ) - timedelta(seconds=late)}]
    return cog, vlc, sent, played


async def main():
    tick = sc.Scheduler.check_schedules.coro

    # VLC down, then up but refusing: kept, and nothing announced. Then it plays, once.
    cog, vlc, sent, played = _cog()
    await tick(cog)
    vlc.playlist = _playlist()
    await tick(cog)
    assert len(cog.scheduled) == 1 and sent == [] and played == ["5"]
    vlc.answers = True
    await tick(cog)
    await tick(cog)
    assert cog.scheduled == [] and played == ["5", "5"]
    assert len(sent) == 1 and "is now playing" in sent[0], sent

    # VLC started it but its answer got lost: count it as started instead of restarting the movie
    cog, vlc, sent, played = _cog()
    vlc.playlist = _playlist()
    await tick(cog)
    vlc.playlist, vlc.state = _playlist(current=True), "playing"
    await tick(cog)
    assert played == ["5"] and cog.scheduled == [] and "is now playing" in sent[0]

    # Over 15 minutes late (the bot was off, or retries ran out): never played, and says so
    cog, vlc, sent, played = _cog(late=sc.LATE_SECONDS + 5)
    vlc.playlist, vlc.answers = _playlist(), True
    await tick(cog)
    assert played == [] and cog.scheduled == [] and len(sent) == 1 and "skipped" in sent[0], sent

    # Not due yet: left alone
    cog, vlc, sent, played = _cog(late=-3600)
    await tick(cog)
    assert len(cog.scheduled) == 1 and not sent and not played

    # A series: the first plays, the others still in the playlist are queued in order
    cog, vlc, sent, played = _cog()
    uris = [f"file:///tv/Show%20S01E0{n}.mkv" for n in (1, 2, 3, 4)]
    vlc.playlist = ET.fromstring("<node>" + "".join(
        f'<leaf id="{n}" name="Show S01E0{n}.mkv" uri="{uris[n - 1]}"/>' for n in (3, 1, 2)) + "</node>")
    vlc.answers, queued = True, []
    vlc.queue_after_current = queued.extend
    cog.scheduled[0].update(title="Show S01E01", uri=uris[0], then=uris[1:], episodes=["S01E01", "S01E02", "S01E03", "S01E04"])
    await tick(cog)
    assert played == ["1"] and queued == [("2", "Show S01E02.mkv"), ("3", "Show S01E03.mkv")]
    assert "Up next: S01E02, S01E03." in sent[0] and "No longer in the playlist: S01E04." in sent[0], sent

    print("schedule run: all checks passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, \
            mock.patch.object(sc, "SCHEDULE_BACKUP_FILE", os.path.join(tmp, "s.json")), \
            mock.patch.object(sc.Config, "get_announce_channel_ids", return_value=[]):
        asyncio.run(main())
