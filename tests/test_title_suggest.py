"""Runnable self-check for suggesting playlist titles when a search finds nothing.

Run from the repo root:  python tests/test_title_suggest.py
"""
import asyncio
import os
import sys
import types
import xml.etree.ElementTree as ET
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.cogs import playlist as pl  # noqa: E402
from src.services.genre_service import GenreService  # noqa: E402

FILES = [
    "Three Colors Red (1994).mkv", "Three Colors Blue (1993).mkv", "City of God (2002).mkv", "The Matrix (1999).mkv",
    "Heat (1995).mkv", "Léon (1994).mkv", "Se7en (1995).mkv", "Dark Matter (2024) - S01E02.mkv", "Dark Matter (2024) - S01E01.mkv",
] + [f"Frieren - {n:02d}.mkv" for n in range(1, 29)]
RADARR = [
    {"title": "City of God", "originalTitle": "Cidade de Deus", "year": 2002, "genres": ["Crime"], "alternateTitles": [{"title": "Miasto Boga"}]},
    {"title": "Three Colors: Red", "originalTitle": "Trois couleurs : Rouge", "year": 1994, "genres": [],
     "movieFile": {"path": "/movies/x/Three Colors Red (1994).mkv"}, "alternateTitles": [{"title": "Tres colores: Rojo"}, {}, None]},
    {"title": "Not in the playlist", "year": 2001, "genres": [], "alternateTitles": None},
]


def make_cog(radarr=True):
    playlist = ET.Element("node")
    for n, name in enumerate(FILES, 1):
        ET.SubElement(playlist, "leaf", id=str(100 + n), name=name, uri=f"file:///m/{quote(name)}")
    service = types.SimpleNamespace(host="r", is_configured=lambda: True, list_movies=lambda: RADARR)
    genres = GenreService([service] if radarr else [], path="/nonexistent/cache.json")
    genres.refresh_radarr()
    tmdb = mock.Mock(search_movies=mock.Mock(return_value=[]), search_tv=mock.Mock(return_value=[]))
    return pl.PlaylistCommands(mock.Mock(), mock.Mock(get_playlist=lambda: playlist), tmdb, None, genres)


def main():
    cog = make_cog()
    numbers = lambda query: [n for n, _ in cog._suggest(query)[0]]
    for query, first in (
        ("three colours red", 1), ("3 colours red", 1), ("three colours red 1994", 1), ("matrx", 4), ("the matrixx", 4), ("leon", 6),
        ("Cidade de Deus", 3), ("miasto boga", 3), ("tres colores rojo", 1),
    ):
        assert not cog._search_items(query), f"{query} is found without suggestions"
        assert numbers(query)[:1] == [first], (query, numbers(query))
    assert set(numbers("three colours")) == {1, 2}
    assert numbers("darc matter") == [9, 8] and numbers("freiren") == list(range(10, 38))  # episodes in order
    assert not cog.tmdb.search_movies.called
    assert cog._suggest("Cidade de Deus")[1] == {3: "Cidade de Deus"} and cog._suggest("three colours red")[1] == {}
    for query in ("heat wave", "inception", "!!!", ""):
        assert numbers(query) == [], query

    # Without Radarr, TMDB names the movie; only what's in the playlist, of about the same year, counts
    cog = make_cog(radarr=False)
    cog.tmdb.search_movies.return_value = [
        {"title": "Inception", "year": 2010}, {"title": "Heat", "year": 1986}, {"title": "City of God", "original_title": "Cidade de Deus", "year": 2003}]
    assert numbers("cidade de deus") == [3]
    cog.tmdb.search_movies.return_value = []
    cog.tmdb.search_tv.return_value = [{"title": "Frieren", "year": 2023}, {"title": "Heat", "year": 1995}]
    assert numbers("sousou no") == list(range(10, 38))

    async def replies():
        cog = make_cog()
        reply = await cog.suggestion_reply(7, "cidade de deus")
        text = reply["embed"].description
        assert "City of God" in text and "also known as" in text and "1 found" in reply["embed"].footer.text, text
        assert "Three Colors Red" in (await cog.suggestion_reply(7, "three colours red"))["embed"].description
        long = await cog.suggestion_reply(7, "freiren")
        assert long["view"].pages == 2 and len(long["view"].to_components()) == 3
        assert await cog.suggestion_reply(7, "inception") is None
        cog.tmdb.search_movies.side_effect = RuntimeError("down")
        assert await cog.suggestion_reply(7, "inception") is None

        # !search and !play_search show them instead of "no matches"
        ctx = mock.MagicMock(author=types.SimpleNamespace(id=7))
        ctx.send = mock.AsyncMock()
        cog.bot.get_cog.return_value = None
        for command in (pl.PlaylistCommands.search_playlist, pl.PlaylistCommands.play_search):
            await command.callback(cog, ctx, query="three colours red")
            assert "Did you mean" in ctx.send.call_args.kwargs["embed"].title
            ctx.send.reset_mock()
            await command.callback(cog, ctx, query="inception")
            ctx.send.assert_awaited_once()
            assert "view" not in ctx.send.call_args.kwargs
    asyncio.run(replies())


if __name__ == "__main__":
    main()
    print("title suggestions: all checks passed")
