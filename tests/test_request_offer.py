"""Runnable self-check for offering a request when a playlist search finds nothing.

Run from the repo root:  python tests/test_request_offer.py
"""
import asyncio
import os
import sys
import types
import xml.etree.ElementTree as ET
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# bot.py reads .env at import and exits on config errors; keep this run self-contained
os.environ.update(WATCH_FOLDERS="", WATCH_FOLDERS_FILE="", ENABLE_VOICE_JOIN="false")
os.environ.setdefault("DISCORD_TOKEN", "test")
import bot  # noqa: E402
from src.cogs.playlist import PlaylistCommands  # noqa: E402

REQUESTS, ELSEWHERE = 50, 60
FOUND = [{"tmdb_id": 1, "title": "Inception", "year": 2010, "overview": "o"}]


def interaction(channel=REQUESTS, user=7):
    return types.SimpleNamespace(
        user=types.SimpleNamespace(id=user, mention=f"<@{user}>"), channel_id=channel, edit_original_response=mock.AsyncMock(),
        followup=types.SimpleNamespace(send=mock.AsyncMock()),
        response=types.SimpleNamespace(send_message=mock.AsyncMock(), defer=mock.AsyncMock()))


def channel(visible=True):
    return mock.Mock(permissions_for=lambda user: types.SimpleNamespace(view_channel=visible),
                     send=mock.AsyncMock(return_value=types.SimpleNamespace(jump_url="https://discord.com/x")))


async def main():
    tmdb = mock.Mock(search_movies=mock.Mock(return_value=FOUND), search_tv=mock.Mock(return_value=[]))
    roles = mock.AsyncMock(return_value=True)
    room = channel()
    with mock.patch.object(bot, "tmdb_service", tmdb), mock.patch.object(bot, "_check_allowed_roles_for_interaction", roles), \
         mock.patch.object(bot.Config, "REQUEST_CHANNEL_ID", REQUESTS), mock.patch.object(bot.overseerr_service, "is_configured", lambda: True), \
         mock.patch.object(bot.bot, "get_channel", lambda _: room):
        # A search with nothing to suggest offers it; when requests are off it doesn't
        cog = PlaylistCommands(mock.Mock(), mock.Mock(get_playlist=lambda: ET.Element("node")),
                               mock.Mock(search_movies=lambda *a: [], search_tv=lambda *a: []), None)
        cog.request_offer = bot._request_offer
        reply = await cog.suggestion_reply(7, "inception")
        assert "Not in the playlist" in reply["embed"].title and [b.label for b in reply["view"].children] == ["Request movie", "Request series"]
        with mock.patch.object(bot.Config, "REQUEST_CHANNEL_ID", 0):
            assert await cog.suggestion_reply(7, "inception") is None

        # In the request channel the picker replaces the offer
        i, view = interaction(), bot._request_offer(7, "inception")["view"]
        await view.movie.callback(i)
        shown = i.edit_original_response.call_args.kwargs
        assert isinstance(shown["view"], bot.MovieRequestSelectView) and "Inception" in shown["embed"].description
        assert view.is_finished() and shown["view"].message is not None and not room.send.called

        # Elsewhere it's posted in the request channel, and the offer links to it
        i, view = interaction(ELSEWHERE), bot._request_offer(7, "inception")["view"]
        await view.movie.callback(i)
        assert room.send.call_args.kwargs["content"] == "<@7>" and isinstance(room.send.call_args.kwargs["view"], bot.MovieRequestSelectView)
        done = i.edit_original_response.call_args.kwargs
        assert "https://discord.com/x" in done["embed"].description and done["view"] is None

        # Not on TMDB: says so, and the other button still works
        i, view = interaction(), bot._request_offer(7, "inception")["view"]
        await view.series.callback(i)
        assert "TMDB has no" in i.followup.send.call_args.args[0] and not view.is_finished() and not view.busy
        await view.movie.callback(i)
        assert i.edit_original_response.called

        # Someone else, no role, or no access to the request channel: nothing is posted
        room.send.reset_mock()
        other = interaction(ELSEWHERE, user=8)
        view = bot._request_offer(7, "inception")["view"]
        await view.movie.callback(other)
        assert "Only the person" in other.response.send_message.call_args.args[0]
        roles.return_value = False
        await view.movie.callback(interaction(ELSEWHERE))
        roles.return_value = True
        hidden, i = channel(visible=False), interaction(ELSEWHERE)
        with mock.patch.object(bot.bot, "get_channel", lambda _: hidden):
            await view.movie.callback(i)
        assert "can't see" in i.followup.send.call_args.args[0] and not hidden.send.called and not room.send.called

        # A year in the search doesn't hide the title from TMDB
        tmdb.search_movies.side_effect = lambda title: FOUND if title == "inception" else []
        assert await bot._request_picker("inception 2010", i.user, "movie") and await bot._request_picker("1917", i.user, "movie") is None


if __name__ == "__main__":
    asyncio.run(main())
    print("request offer: all checks passed")
