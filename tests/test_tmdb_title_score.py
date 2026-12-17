"""Runnable self-check for TMDB title scoring (no network).

Run from the repo root:  python tests/test_tmdb_title_score.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.services.tmdb_service import TMDBService
from src.utils.media_utils import MediaUtils

svc = TMDBService.__new__(TMDBService)


def score(search, title, year=2023, item_year=2023):
    return svc._compute_title_score(search, title, '', year, item_year, 0.0, 0)


# '&' and 'and' are the same title
assert score("Love and Death", "Love & Death") == score("Love & Death", "Love & Death") == 150.0
# '&' no longer collapses into a different title ("lovedeath" in "lovedeathdog")
assert score("Love & Death", "Love & Death") > score("Love & Death", "Love Death Dog") + 50
# A short title buried in a long one is a weak partial, not a near-exact match
assert score("Love and Death", "10 Stories About Love and Death", item_year=2026) < score("Love and Death", "Love & Death")
assert score("Love and Death", "10 Stories About Love and Death", item_year=2023) < 100
# Near-exact partials still score high
assert score("Dune Part Two", "Dune: Part Two") == 150.0
# Bracketed year is kept; non-Latin alternate title in parens is dropped
assert MediaUtils.parse_movie_filename("Red Sorghum (紅高粱) [1988].mkv") == ("Red Sorghum", 1988)
assert MediaUtils.parse_tv_filename("Red Sorghum (紅高粱) [1988].mkv") == ("Red Sorghum", None, None, 1988)
# ...but not when it's the only title, and Latin parentheticals like (US) stay
assert MediaUtils.parse_movie_filename("紅高粱 (1988).mkv") == ("紅高粱", 1988)
assert MediaUtils.parse_tv_filename("The Office (US) S02E01.mkv")[0] == "The Office (US)"
# Non-year bracket tags are still dropped
assert MediaUtils.parse_tv_filename("Show [2023] S01E02 [eztv].mkv") == ("Show", 1, 2, 2023)
# Dotted initialisms survive display cleaning (the H in V.H.S used to be dropped as a codec
# leftover, leaving "V S"), and codec tags are still stripped
show = MediaUtils.clean_filename_for_display
assert show("V.H.S.2012.1080p.BluRay.x264.mkv") == "V.H.S. (2012)"
assert show("V.H.S.94.2021.1080p.mkv") == "V.H.S. 94 (2021)"
assert show("V H S (2012).mkv") == "V H S (2012)"
assert show("L.A.Confidential.1997.mkv") == "L.A. Confidential (1997)"
assert show("H.P. Lovecraft (2020).mkv") == "H.P. Lovecraft (2020)"
assert show("Some.Movie.2019.1080p.WEB-DL.DDP5.1.H.264-NTb.mkv") == "Some Movie (2019)"
assert show("Movie.2020.1080p.H_265.mkv") == "Movie (2020)"
# Presence and voice status clean VLC names that may have no extension; only video
# extensions are cut, so a clean name stays as it is
assert show("V.H.S") == "V.H.S"
assert show("V.H.S. 94 (2021)", max_length=120) == "V.H.S. 94 (2021)"
assert show("Maybe Today (2022) {imdb-tt21100400} [WEBDL-1080p][EAC3 2.0][x264]-MARK.mkv") == "Maybe Today (2022)"
# A year-filtered search hit counts as that year even if its primary release differs
# (TMDB's `year` matches any release date; Hamilton is Disney+ 2020, primary 2025)
import src.services.tmdb_service as tmdb_mod
class _Search:
    def movie(self, query, year=None):
        return {'results': [{'title': 'Hamilton', 'original_title': 'Hamilton', 'release_date': '2025-09-05'}]}
tmdb_mod.tmdb.Search = _Search
svc.logger = __import__('logging').getLogger('test')
best_score, best = svc._find_best_movie_result('Hamilton', 2020)
assert best_score == 150.0 and best['matched_year'] == 2020
# A year-filtered hit that matched on an alternative title scores as an exact match
# ("Deadly Games" 1989 is "3615 code Père Noël"), so a same-named TV show can't outscore it
class _AltSearch:
    def movie(self, query, year=None):
        return {'results': [{'id': 1, 'title': 'Dial Code Santa Claus',
                             'original_title': '3615 code Père Noël', 'release_date': '1989-11-22'}]}
class _Movies:
    def __init__(self, movie_id):
        pass
    def alternative_titles(self):
        return {'titles': [{'title': 'Deadly Games'}, {'title': 'Game Over'}]}
tmdb_mod.tmdb.Search = _AltSearch
tmdb_mod.tmdb.Movies = _Movies
best_score, best = svc._find_best_movie_result('Deadly Games', 1989)
assert best_score == 150.0 and best['title'] == 'Dial Code Santa Claus'
# An IMDb ID in the filename (Radarr's "{imdb-tt…}") finds the film directly, even when TMDB
# has no title like the filename's ("Maybe Today" is listed only as "Ngayon Kaya")
class _Find:
    def __init__(self, imdb_id):
        assert imdb_id == 'tt21100400'
    def info(self, external_source):
        return {'movie_results': [{'id': 703727, 'title': 'Ngayon Kaya'}]}
class _MoviesInfo:
    def __init__(self, movie_id):
        self.movie_id = movie_id
    def info(self):
        return {'id': self.movie_id, 'title': 'Ngayon Kaya', 'overview': ''}
class _NoSearch:
    def movie(self, **kwargs):
        raise AssertionError("title search should not run when the IMDb ID matched")
tmdb_mod.tmdb.Find = _Find
tmdb_mod.tmdb.Movies = _MoviesInfo
tmdb_mod.tmdb.Search = _NoSearch
svc.api_key = 'test'
name = 'Maybe Today (2022) {imdb-tt21100400} [WEBDL-1080p][EAC3 2.0][x264]-MARK.mkv'
embed = svc.get_movie_metadata('Maybe Today', 2022, file_path='file:///movies/' + name.replace(' ', '%20'))
assert embed.title == 'Ngayon Kaya' and svc._last_match_score == 200.0
# ...and the {imdb-…} tag stays out of the TV title
assert MediaUtils.parse_tv_filename(name)[0] == 'Maybe Today'
print("ok")
