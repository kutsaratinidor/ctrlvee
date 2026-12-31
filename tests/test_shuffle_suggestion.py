"""Runnable self-check for the "Play in order" button after playing an episode.

Run from the repo root:  python tests/test_shuffle_suggestion.py
"""
import asyncio
import os
import sys
import types
import xml.etree.ElementTree as ET
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.cogs import playback as pb  # noqa: E402
from src.config import Config  # noqa: E402
from src.services.vlc_controller import VLCController  # noqa: E402

FILES = ["Heat (1995).mkv", "[Grp] Frieren - 01 (1080p).mkv", "[Grp] Frieren - 02 (1080p).mkv", "Dark S01E01.mkv", "Up (2009).mkv"]


def make_cog(shuffle=True, queued=None):
    playlist = ET.Element("node")
    for n, name in enumerate(FILES, 1):
        ET.SubElement(playlist, "leaf", id=str(n), name=name, uri=f"file:///m/{name}")
    vlc = VLCController.__new__(VLCController)
    vlc.logger, vlc._queued_items, vlc._save_queue_backup = mock.Mock(), queued or {}, mock.Mock()
    vlc.random, vlc.up = shuffle, True
    vlc.get_status = lambda: ET.fromstring(f"<root><random>{str(vlc.random).lower()}</random></root>") if vlc.up else None
    vlc.get_playlist = lambda: playlist

    def send_command(command, params=None):
        assert command == "pl_random"
        vlc.random = not vlc.random
        return ET.Element("root")
    vlc.send_command = send_command
    cog = pb.PlaybackCommands.__new__(pb.PlaybackCommands)
    cog.vlc, cog._playback_guard = vlc, mock.Mock(return_value=(True, ""))
    return cog, playlist.findall("leaf")


def interaction(user=1):
    return types.SimpleNamespace(
        user=types.SimpleNamespace(id=user), edit_original_response=mock.AsyncMock(), followup=types.SimpleNamespace(send=mock.AsyncMock()),
        response=types.SimpleNamespace(send_message=mock.AsyncMock(), edit_message=mock.AsyncMock()))


async def play(cog, item):
    send = mock.AsyncMock()
    await cog.send_loading(send, types.SimpleNamespace(id=1), item, "Loading")
    send.assert_awaited_once()
    return send.call_args.args[0], send.call_args.kwargs.get("view")


async def main():
    # Only for an episode, with shuffle on, that has another of its series right after it
    cog, items = make_cog()
    for n in (0, 2, 3, 4):
        assert await play(cog, items[n]) == ("Loading", None), FILES[n]
    assert (await play(make_cog(shuffle=False)[0], items[1]))[1] is None
    cog.vlc.up = False
    assert (await play(cog, items[1]))[1] is None
    cog.vlc.up = True
    text, view = await play(cog, items[1])
    assert "Shuffle is on" in text and [b.label for b in view.children] == ["Play in order"] and "Frieren - 02" in text

    # Someone else, someone outside the room, and a VLC that's down change nothing
    other = interaction(user=2)
    await view.turn_off.callback(other)
    assert other.response.send_message.call_args.kwargs["ephemeral"] and cog.vlc.random
    cog._playback_guard.return_value = (False, "You must be in **Room**")
    outside = interaction()
    await view.turn_off.callback(outside)
    assert "must be in" in outside.response.send_message.call_args.args[0] and cog.vlc.random
    cog._playback_guard.return_value, cog.vlc.up = (True, ""), False
    down = interaction()
    await view.turn_off.callback(down)
    assert "Could not" in down.followup.send.call_args.args[0] and not view.is_finished()
    down.response.edit_message.assert_awaited_once_with(view=view)
    assert view.turn_off.label == "Play in order" and not view.turn_off.disabled  # Ready for another try
    cog.vlc.up = True

    i = interaction()
    with mock.patch.object(Config, "IDLE_SHUFFLE_MINUTES", 10), mock.patch.object(Config, "VOICE_JOIN_CHANNEL_ID", 5):
        await view.turn_off.callback(i)
    done = i.edit_original_response.call_args.kwargs
    assert not cog.vlc.random and done["view"] is None and "Frieren - 02" in done["content"] and "10 minutes" in done["content"], done

    # With something queued, that's named instead, unless it's the item that was just played
    queue = {"5": {"item_id": "5", "item_name": "Up (2009).mkv", "queue_order": 1}}
    cog, items = make_cog(queued=queue)
    assert await play(cog, items[1]) == ("Loading\nUp next from the queue: **Up (2009)**", None)
    assert await play(cog, items[4]) == ("Loading", None)

    # Queued meanwhile, which paused shuffle: it stays off after the queue, and the queue is up next
    cog, items = make_cog()
    _, view = await play(cog, items[1])
    cog.vlc.random = False
    cog.vlc._queued_items = {"5": {"item_id": "5", "item_name": "Up (2009).mkv", "queue_order": 1, "restore_shuffle": True}}
    i = interaction()
    await view.turn_off.callback(i)
    assert not cog.vlc.random and not cog.vlc._queued_items["5"]["restore_shuffle"]
    assert "Up (2009)" in i.edit_original_response.call_args.kwargs["content"]

    # Unused, the suggestion goes away
    cog, items = make_cog()
    _, view = await play(cog, items[1])
    view.message = mock.Mock(edit=mock.AsyncMock())
    await view.on_timeout()
    view.message.edit.assert_awaited_once_with(content="Loading", view=None)


if __name__ == "__main__":
    asyncio.run(main())
    print("shuffle suggestion: all checks passed")
