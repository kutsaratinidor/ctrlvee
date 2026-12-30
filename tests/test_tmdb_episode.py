"""Runnable self-check for matching anime-numbered episodes on TMDB (no network).

Run from the repo root:  python tests/test_tmdb_episode.py
"""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.cogs.playback import PlaybackCommands  # noqa: E402
from src.services import tmdb_service as tm  # noqa: E402
from src.utils.sticky_tracks import season_folder, sure_episode  # noqa: E402


def lookup(name, uri, series=(), movies=()):
    """((title, is_movie) or (None, is_movie), TV lookups, movie searches) with only these titles on TMDB."""
    svc = tm.TMDBService.__new__(tm.TMDBService)
    svc.api_key, svc.logger = "key", mock.Mock()
    tv, searched = [], []

    def get_tv(title, season=None, year=None):
        tv.append((title, season))
        svc._last_match_score = 100.0
        return tm.discord.Embed(title=title) if title in series else None

    def find_movie(title, year):
        searched.append(title)
        return (100.0, {"id": title, "title": title}) if title in movies else None
    svc.get_tv_metadata, svc._find_best_movie_result = get_tv, find_movie
    svc._build_embed_from_movie_info = lambda info: tm.discord.Embed(title=info["title"])
    with mock.patch.object(tm.tmdb, "Movies", lambda title: mock.Mock(info=lambda: {"title": title})):
        embed, is_movie = svc.lookup_media_embed(name, uri)
    return (embed and embed.title, is_movie), tv, searched


SAIKI = "Saiki Kusuo no Psi-nan 2 - 22.mkv"
CHELSEA = ("Season 02", "Season 2")


def main():
    # The season number at the end of the title goes when TMDB doesn't know it, and "Season 02" is no movie
    found, tv, movies = lookup(SAIKI, "file:///a/Saiki/Season%2002/" + SAIKI, ["Saiki Kusuo no Psi-nan"], CHELSEA)
    assert found == ("Saiki Kusuo no Psi-nan", False) and tv == [("Saiki Kusuo no Psi-nan 2", 2), ("Saiki Kusuo no Psi-nan", 2)] and not movies
    # Without its extension, as VLC names it, and outside a season folder
    assert lookup(SAIKI[:-4], "file:///a/x.mkv", ["Saiki Kusuo no Psi-nan"])[1][-1] == ("Saiki Kusuo no Psi-nan", 2)
    # A title that really ends in a number is tried as it is first
    assert lookup("Kaiju No 8 - 05.mkv", "file:///a/Kaiju No 8 - 05.mkv", ["Kaiju No 8", "Kaiju No"])[0][0] == "Kaiju No 8"
    # Else the series folder; nothing found stays nothing, not a movie called after the folder
    uri = "file:///a/The%20Disastrous%20Life%20of%20Saiki%20K.%20(2016)/Season%2002/" + SAIKI
    found, tv, _ = lookup(SAIKI, uri, ["The Disastrous Life of Saiki K"], CHELSEA)
    assert found == ("The Disastrous Life of Saiki K", False) and tv[-1][1] == 2, tv
    assert lookup(SAIKI, "file:///a/Season%2002/" + SAIKI, [], CHELSEA)[0] == (None, False)
    # Movies: the folder helps when it has a year or resembles the file, generic folders don't
    assert lookup("abc-heat.mkv", "file:///m/Heat%20(1995)/abc-heat.mkv", [], ["Heat"])[0] == ("Heat", True)
    assert lookup("xyz.mkv", "file:///Movies/xyz.mkv", [], ["Movies"])[0] == (None, False)
    assert lookup("Heat (1995).mkv", "file:///Movies/Heat (1995).mkv", [], ["Heat"])[0] == ("Heat", True)
    # Explicit episodes as before
    assert lookup("Show.Name.S02E03.mkv", "file:///t/Show.Name.S02E03.mkv", ["Show Name"], ["Show Name"])[:2] == (("Show Name", False), [("Show Name", 2)])

    for name in ("[Grp] Frieren - 05 (1080p).mkv", "Frieren - 05v2", "One Piece - 1084.mkv", "Show S01E02.mkv"):
        assert sure_episode(name), name
    for name in ("Halloween - 20 Years Later (1998).mkv", "Rocky - 2.mkv", "Heat - 1995.mkv", "Blade Runner 2049 (2017).mkv", "Heat (1995).mkv"):
        assert not sure_episode(name, "file:///Movies/" + name), name
    assert season_folder("file:///a/Show/Season%2002/x.mkv") == ("Show", 2) and season_folder("C:\\tv\\Show\\Specials\\x.mkv") == ("Show", 0)
    assert season_folder("file:///a/Series/x.mkv") is None and season_folder(None) is None
    label = PlaybackCommands._episode_label
    assert label(SAIKI, None) == "E22" and label("Show S02E03.mkv", None) == "S02E03" and label("Heat (1995).mkv", None) is None


if __name__ == "__main__":
    main()
    print("tmdb episodes: all checks passed")
