"""Runnable self-check for keeping audio and subtitle choices across a series' episodes.

Run from the repo root:  python tests/test_sticky_tracks.py
"""
import asyncio
import os
import sys
import types
import xml.etree.ElementTree as ET
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.cogs import playback as pb  # noqa: E402
from src.services.vlc_controller import VLCController  # noqa: E402
from src.utils.sticky_tracks import match, remember, show_key  # noqa: E402

# (type, language, description), numbered as VLC streams from 1; the shape VLC 3.0.24 reports
GRP = [("Audio", "English", "Dub"), ("Audio", "Japanese", "Original"),
       ("Subtitle", "English", "Signs & Songs"), ("Subtitle", "English", "Full")]
OTHER = [("Audio", "Japanese", "FLAC"), ("Audio", "English", "FLAC"),
         ("Subtitle", "Spanish", "Dialogo"), ("Subtitle", "English", "Dialogue"), ("Subtitle", "English", "Signs")]


def status(streams, state="playing", time=5):
    root = ET.Element("root")
    ET.SubElement(root, "state").text = state
    ET.SubElement(root, "time").text = str(time)
    info = ET.SubElement(root, "information")
    for n, values in enumerate(streams, 1):
        category = ET.SubElement(info, "category", name=f"Stream {n}")
        for field, value in zip(("Type", "Language", "Description"), values):
            if value:
                ET.SubElement(category, "info", name=field).text = value
    return root


def item(n, name):
    return ET.Element("leaf", id=str(n), uri=f"file:///a/{name}")


def check_names():
    for name in ("Show.Name.S01E05.1080p.mkv", "[Grp] Show Name - 05 (1080p).mkv", "[Grp] Show Name - 105v2 [ABCD1234].mkv",
                 "Show Name - 05 - The Title.mkv", "Show_Name_-_05.mkv", "Show Name Episode 5.mkv", "Show Name S21E1084.mkv",
                 "Show%20Name%20(2024)%20-%20S02E03.mkv"):
        assert show_key(f"file:///a/{name}") == "show name", (name, show_key(name))
    for name in ("Heat (1995).mkv", "Heat.1995.1080p.BluRay.x264-GRP.mkv", "Se7en (1995).mkv", "Apollo 13 (1995).mkv", None):
        assert show_key(name) is None, (name, show_key(name))


def check_match():
    vlc = VLCController("h", 1, "p", queue_backup_file="/nonexistent/q")
    subs = lambda streams: vlc.get_subtitle_tracks(status(streams))
    full = remember(subs(GRP)[1], subs(GRP))
    assert match(full, subs(OTHER))["description"] == "Dialogue"
    assert match(full, subs([("Subtitle", "English", "Signs")])) is None  # signs don't replace full subs
    assert match(full, subs([("Subtitle", "French", "Full")])) is None
    unnamed = [("Subtitle", "", ""), ("Subtitle", "", "")]
    second = remember(subs(unnamed)[1], subs(unnamed))
    assert match(second, subs(unnamed))["index"] == 2
    assert match(second, []) is None


async def check_binge():
    vlc = VLCController("h", 1, "p", queue_backup_file="/nonexistent/q")
    sent = []
    vlc.set_audio_track = lambda v: sent.append(("audio", v)) or True
    vlc.set_subtitle_track = lambda v: sent.append(("sub", v)) or True
    room = mock.Mock(spec=pb.discord.VoiceChannel)
    ann = types.SimpleNamespace(id=1, bot=False)
    room.members = [ann]
    cog = pb.PlaybackCommands(types.SimpleNamespace(get_channel=lambda i: room), vlc, mock.Mock(), None)
    clock = mock.patch.object(pb.time, "monotonic", return_value=1000.0).start()

    async def play(it, streams, **k):
        sent.clear()
        for _ in range(3):
            await cog._apply_kept_tracks(status(streams, **k), k.get("state", "playing"), it)
        return sorted(sent)

    ep1, ep2, ep3 = (item(n, f"Show - 0{n}.mkv") for n in (1, 2, 3))
    movie = item(9, "Heat (1995).mkv")
    assert await play(ep1, GRP) == []  # nothing chosen yet
    audio, subs = vlc.get_audio_tracks(status(GRP)), vlc.get_subtitle_tracks(status(GRP))
    assert "next episodes" in cog.keep_track("audio", audio[1], audio)
    cog.keep_track("subtitle", subs[1], subs)

    assert await play(ep2, GRP, time=0) == []  # not running yet
    assert await play(ep2, []) == []  # tracks not listed yet
    assert await play(ep2, GRP) == [("audio", 2), ("sub", 4)]
    assert await play(ep2, GRP) == []  # once per episode, so a manual change isn't fought
    assert await play(ep3, OTHER) == [("audio", 1), ("sub", 4)]  # another release, other order
    assert cog.selected_audio_stream_index == 1
    assert await play(movie, GRP) == [] and cog.keep_track("audio", audio[0], audio) == ""
    assert await play(ep3, OTHER) == [("audio", 1), ("sub", 4)]  # a movie in between doesn't end it
    await play(ep3, OTHER, state="stopped")
    assert await play(ep3, OTHER) == [("audio", 1), ("sub", 4)]  # stopped, then started again

    cog.keep_track("subtitle", "off", subs)
    assert await play(ep1, GRP) == [("audio", 2), ("sub", -1)]
    # Next/previous go through off, 3 and 4, and the result is kept
    vlc.get_status = lambda: status(GRP)
    sent.clear()
    replies = [await cog.cycle_subtitle(step) for step in (1, 1, 1, -1, -1)]
    assert sent == [("sub", v) for v in (3, 4, -1, 4, 3)] and all(ok for ok, _ in replies)
    assert "1 of 2: English / Signs & Songs" in replies[0][1] and "off" in replies[2][1]
    assert await play(ep2, GRP) == [("audio", 2), ("sub", 3)]
    vlc.get_status = lambda: status([])
    assert (await cog.cycle_subtitle(1))[0] is False

    room.members = [types.SimpleNamespace(id=2, bot=True)]
    await play(ep2, GRP)
    clock.return_value += pb.STICKY_IDLE_SECONDS - 1
    await play(ep2, GRP)
    room.members = [ann]  # back in time
    assert await play(ep3, GRP) == [("audio", 2), ("sub", 3)]
    room.members = []
    await play(ep3, GRP)
    clock.return_value += pb.STICKY_IDLE_SECONDS
    await play(ep3, GRP)
    room.members = [ann]
    assert await play(ep1, GRP) == [] and not cog._sticky  # binge over
    mock.patch.stopall()


if __name__ == "__main__":
    check_names()
    check_match()
    asyncio.run(check_binge())
    print("sticky tracks: all checks passed")
