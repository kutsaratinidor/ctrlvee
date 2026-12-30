import logging
import os
import re
import threading
import discord
import tmdbsimple as tmdb
from urllib.parse import unquote
from ..utils import sticky_tracks

tmdb.REQUESTS_TIMEOUT = 10  # The library waits forever by default


class TMDBService:
    _scores = threading.local()

    @property
    def _last_match_score(self) -> float:
        """Score of the last match in this thread: lookups run side by side in worker threads."""
        return getattr(self._scores, 'value', 0.0)

    @_last_match_score.setter
    def _last_match_score(self, score: float) -> None:
        self._scores.value = score

    def __init__(self, api_key=None):
        """Initialize TMDB service using config or provided API key
        
        Args:
            api_key: TMDB API key (defaults to config)
        """
        from ..config import Config
        self.api_key = api_key or Config.TMDB_API_KEY
        self.logger = logging.getLogger(__name__)
        if self.api_key:
            tmdb.API_KEY = self.api_key

    @staticmethod
    def _norm(s: str) -> str:
        # '&' and 'and' are interchangeable in release names ("Love & Death" vs "Love.and.Death")
        s = s.lower().replace('&', ' and ')
        return ''.join(ch for ch in s if ch.isalnum())

    def _compute_title_score(self, search_title: str, item_title: str, item_original_title: str, target_year: int | None, item_year: int | None, popularity: float, vote_count: int) -> float:
        """Compute a matching score for a search result.
        
        Args:
            search_title: The title being searched for
            item_title: The result's primary title
            item_original_title: The result's original title
            target_year: The year being searched for (None if not provided)
            item_year: The result's release/air year
            popularity: The result's TMDB popularity score
            vote_count: The result's vote count
            
        Returns:
            A float score (higher is better, typically 0-200+)
        """
        norm = self._norm

        def partial(a: str, b: str) -> float:
            # Scale by length so a short title buried in a long one ("Love and Death" in
            # "10 Stories About Love and Death") doesn't score like a near-exact match
            if a and b and (a in b or b in a):
                return 50.0 * min(len(a), len(b)) / max(len(a), len(b))
            return 0.0

        target = norm(search_title)
        n = norm(item_title)
        n_orig = norm(item_original_title)
        
        score = 0.0
        
        # Title matching: exact match is best, then check original_title (for anime/foreign content)
        if n == target or n_orig == target:
            score += 100.0  # Exact match bonus
        else:
            score += max(partial(target, n), partial(target, n_orig))
        
        # Year matching: exact year match, then proximity
        if target_year and item_year:
            if item_year == target_year:
                score += 50.0  # Exact year match
            else:
                # Penalize by year distance (max penalty at 5+ years)
                year_diff = abs(item_year - target_year)
                score += max(0, 50.0 - (year_diff * 10.0))
        elif not target_year:
            # No year provided, slight bonus for recent releases
            score += 5.0
        
        # Popularity/quality indicators (helps differentiate similar titles)
        if popularity > 0:
            score += min(20.0, popularity * 0.5)  # Cap at 20 points
        if vote_count > 100:
            score += min(10.0, vote_count / 100)  # Cap at 10 points
        
        return score

    def _find_best_movie_result(self, title: str, year: int | None) -> tuple | None:
        """Two-pass TMDB movie search (with year → without year).

        Returns (score, result_dict) for the best match, or None if no results found.
        """
        search = tmdb.Search()
        response = None
        year_filtered = False
        if year:
            response = search.movie(query=title, year=year)
            year_filtered = bool(response.get('results'))
            try:
                res = response.get('results') or []
                self.logger.info(f"TMDB movie results (with year): count={len(res)} sample={[(r.get('title') or r.get('original_title')) for r in res[:5]]}")
            except Exception:
                pass
            if not response.get('results'):
                self.logger.info(f"TMDB movie lookup returned no results with year={year}; retrying without year")
                response = search.movie(query=title)
                try:
                    res = response.get('results') or []
                    self.logger.info(f"TMDB movie results (no year): count={len(res)} sample={[(r.get('title') or r.get('original_title')) for r in res[:5]]}")
                except Exception:
                    pass
        else:
            response = search.movie(query=title)
            try:
                res = response.get('results') or []
                self.logger.info(f"TMDB movie results: count={len(res)} sample={[(r.get('title') or r.get('original_title')) for r in res[:5]]}")
            except Exception:
                pass

        if not response or not response.get('results'):
            return None

        best = None
        for item in response['results']:
            rd = item.get('release_date') or ''
            item_year = int(rd[:4]) if rd[:4].isdigit() else None
            # TMDB's `year` filter matches any release date, not just the primary one, so a
            # year-filtered hit did release that year (Hamilton: Disney+ 2020, primary 2025).
            if year_filtered:
                item_year = year
            item['matched_year'] = item_year
            names = [item.get('title') or '', item.get('original_title') or '']
            # TMDB also matches alternative titles: "Deadly Games" (1989) is the English title of
            # "3615 code Père Noël". Score those too, but only for year-filtered hits whose
            # titles don't match, to keep it to an extra call or two.
            if year_filtered and self._norm(title) not in map(self._norm, names):
                try:
                    alts = tmdb.Movies(item['id']).alternative_titles().get('titles') or []
                    names += [a.get('title') or '' for a in alts]
                except Exception as e:
                    self.logger.debug(f"TMDB alternative titles failed for id={item.get('id')}: {e}")
            score = max(
                self._compute_title_score(
                    title, name, '', year, item_year, item.get('popularity', 0.0), item.get('vote_count', 0),
                )
                for name in names
            )
            if best is None or score > best[0]:
                best = (score, item)

        return best

    def movie_genres(self, title: str, year: int | None = None) -> list[str] | None:
        """Genre names of the best TMDB movie match: [] when nothing matched, None on an error
        (so the caller can try again later). Search results carry genre ids, so this is one
        search plus a once-only fetch of the genre names."""
        if not self.api_key or not title:
            return None
        try:
            if getattr(self, '_genre_names', None) is None:
                self._genre_names = {g['id']: g['name'] for g in tmdb.Genres().movie_list().get('genres', [])}
            best = self._find_best_movie_result(title, year)
            if best is None:
                return []
            result = best[1]
            # Best isn't always right: the search returns something for nearly any title.
            # Wrong genres are worse than none, so require the title to match closely (exact,
            # or containing most of it) and the year to be within one (festival vs release).
            title_score = self._compute_title_score(
                title, result.get('title') or '', result.get('original_title') or '', None, None, 0, 0
            ) - 5.0  # no-year bonus
            result_year = result.get('matched_year')
            if title_score < 40 or (year and result_year and abs(result_year - year) > 1):
                self.logger.info(
                    f"TMDB genre lookup: '{result.get('title')}' ({result_year}) too far from "
                    f"'{title}' ({year}); treating as no match"
                )
                return []
            return [self._genre_names[i] for i in result.get('genre_ids') or [] if i in self._genre_names]
        except Exception as e:
            self.logger.error(f"TMDB genre lookup failed for title='{title}' year={year}: {e}")
            return None

    def search_movies(self, title: str, limit: int = 5) -> list[dict]:
        """Search TMDB for movies matching a title, for user-facing pick lists."""
        return self._search_candidates('movie', title, limit)

    def search_tv(self, title: str, limit: int = 5) -> list[dict]:
        """Search TMDB for TV series matching a title, for user-facing pick lists."""
        return self._search_candidates('tv', title, limit)

    def _search_candidates(self, media_type: str, title: str, limit: int) -> list[dict]:
        """Unlike _find_best_movie_result (which collapses to a single best guess),
        this returns up to `limit` raw candidates in TMDB's own relevance order.

        Returns:
            List of dicts: {tmdb_id, title, original_title, year, overview, poster_path}. Empty list
            if unconfigured, no results, or on error.
        """
        if not self.api_key:
            self.logger.warning("No TMDB API key found")
            return []
        is_tv = media_type == 'tv'
        try:
            search = tmdb.Search()
            response = search.tv(query=title) if is_tv else search.movie(query=title)
            results = (response or {}).get('results') or []
            candidates = []
            for item in results[:limit]:
                release_date = item.get('first_air_date' if is_tv else 'release_date') or ''
                year = int(release_date[:4]) if len(release_date) >= 4 and release_date[:4].isdigit() else None
                candidates.append({
                    'tmdb_id': item.get('id'),
                    'title': (item.get('name') or item.get('original_name') if is_tv else item.get('title') or item.get('original_title')) or 'Untitled',
                    'original_title': item.get('original_name' if is_tv else 'original_title'),
                    'year': year,
                    'overview': item.get('overview') or '',
                    'poster_path': item.get('poster_path'),
                })
            return candidates
        except Exception as e:
            self.logger.error(f"Error searching TMDB {media_type} for title='{title}': {e}")
            return []

    @staticmethod
    def _original_language(info: dict) -> str | None:
        """Readable original language from a TMDB details dict, e.g. 'Korean'.

        TMDB gives only an ISO 639-1 code in `original_language`; its English name
        comes from the matching `spoken_languages` entry, else the bare code.
        """
        code = info.get('original_language')
        if not code:
            return None
        for lang in info.get('spoken_languages') or []:
            if lang.get('iso_639_1') == code and lang.get('english_name'):
                return lang['english_name']
        return code.upper()

    def _build_embed_from_movie_info(self, movie_info: dict) -> discord.Embed:
        """Build a Discord embed from a TMDB movie info dict."""
        embed = discord.Embed(
            title=movie_info['title'],
            description=movie_info['overview'],
            color=discord.Color.blue(),
            url=f"https://www.themoviedb.org/movie/{movie_info['id']}"
        )
        if movie_info.get('release_date'):
            embed.add_field(name="Release Date", value=movie_info['release_date'], inline=True)
        if movie_info.get('runtime'):
            embed.add_field(name="Runtime", value=f"{movie_info['runtime']} minutes", inline=True)
        if movie_info.get('vote_average'):
            embed.add_field(name="Rating", value=f"⭐ {movie_info['vote_average']:.1f}/10", inline=True)
        if movie_info.get('genres'):
            embed.add_field(name="Genre", value=', '.join([g['name'] for g in movie_info['genres']]), inline=True)
        if language := self._original_language(movie_info):
            embed.add_field(name="Original Language", value=language, inline=True)
        if movie_info.get('poster_path'):
            embed.set_thumbnail(url=f"https://image.tmdb.org/t/p/w500{movie_info['poster_path']}")
        return embed

    def lookup_media_embed(self, name: str, uri: str | None = None) -> tuple:
        """(embed, is_movie) for a playlist file, picked the way Now Playing does.

        An episode (S01E02, 1x02, or "Show - 05" as anime is numbered) goes to TV. Otherwise both
        movie and TV are looked up and the movie wins unless TV scores over 10 points
        higher, with a plain TV
        lookup by the movie title as the last resort.
        """
        from ..utils.media_utils import MediaUtils
        title, year = MediaUtils.parse_movie_filename(name)
        tv_title, tv_season, tv_episode, tv_year = MediaUtils.parse_tv_filename(name)
        has_explicit_episode = bool(tv_episode) or bool(re.search(r"(?i)(s\d{1,2}e\d{1,2}|\d{1,2}x\d{1,2})", name))
        episode = sticky_tracks.sure_episode(name, uri)
        if episode or (has_explicit_episode and tv_title):
            series, season, _, series_year = episode or (tv_title, tv_season, tv_episode, tv_year)
            embed = self._find_series(series, season, series_year, uri)
            if embed or has_explicit_episode:
                return embed, False

        movie_embed, movie_score = None, 0.0
        tv_embed, tv_score = None, 0.0
        if title:
            movie_embed = self.get_movie_metadata(title, year, file_path=uri)
            movie_score = getattr(self, '_last_match_score', 0.0)
        if tv_title:
            tv_embed = self.get_tv_metadata(tv_title, tv_season, tv_year)
            tv_score = getattr(self, '_last_match_score', 0.0)

        if tv_embed and movie_embed:
            # No episode marker: a lone file is usually a movie, so TV has to win clearly
            # (Hamilton 2020 vs the TV series "Agent Hamilton", original title "Hamilton").
            chosen = tv_embed if tv_score > movie_score + 10 else movie_embed
            return chosen, chosen is movie_embed
        if tv_embed:
            return tv_embed, False
        if movie_embed:
            return movie_embed, True
        return (self.get_tv_metadata(title) if title else None), False

    def _find_series(self, title: str, season: int | None, year: int | None, uri: str | None):
        """TV embed for an episode: by its title, else without the season number anime titles end in
        ("Saiki Kusuo no Psi-nan 2"), else by the series folder above "Season 02"."""
        folder, folder_season = sticky_tracks.season_folder(uri) or ("", None)
        tries = [(title, folder_season if season is None else season, year)]
        numbered = re.search(r"(?i)^(.*\w.*?)\s+(?:season\s*|s)?([2-9])(?:nd\s+season|rd\s+season|th\s+season)?$", title)
        if numbered:  # Only after the full title, which may really end in a number
            tries.append((numbered[1], int(numbered[2]) if season is None else season, year))
        if folder:
            from ..utils.media_utils import MediaUtils
            name, folder_year = MediaUtils.parse_movie_filename(folder)
            tries.append((name, folder_season if season is None else season, folder_year))
        tried = set()
        for name, number, aired in tries:
            if name and name.lower() not in tried:
                tried.add(name.lower())
                embed = self.get_tv_metadata(name, number, aired)
                if embed:
                    return embed
        return None

    def get_movie_metadata(self, title: str, year: int | None = None, file_path: str | None = None):
        """Get movie metadata from TMDB.

        Falls back through multiple title candidates when the primary lookup fails:
        1. Original parsed title (with year, then without)
        2. Pre-AKA and post-AKA parts when 'AKA' is present in the title
        3. Parent folder name derived from file_path (typically contains a clean title + year)

        Args:
            title: Clean movie title
            year: Optional release year to disambiguate results
            file_path: Optional file URI or filesystem path; its parent directory name
                       is used as a last-resort search term.
        """
        if not self.api_key:
            self.logger.warning("No TMDB API key found")
            return None

        try:
            # Radarr names files with the IMDb ID ("{imdb-tt21100400}"): an exact match, and the
            # only way to find films TMDB lists under another title ("Maybe Today" is "Ngayon Kaya")
            imdb_id = re.search(r'\btt\d{7,10}\b', unquote(str(file_path or '')) + ' ' + (title or ''))
            if imdb_id:
                found = tmdb.Find(imdb_id.group(0)).info(external_source='imdb_id').get('movie_results') or []
                if found:
                    self.logger.info(f"TMDB movie match by IMDb ID {imdb_id.group(0)}: '{found[0].get('title')}'")
                    self._last_match_score = 200.0  # above any title score, so a TV guess can't beat it
                    return self._build_embed_from_movie_info(tmdb.Movies(found[0]['id']).info())

            self.logger.info(f"TMDB movie lookup: title='{title}' year={year}")

            # Build ordered list of (title, year) candidates to try
            candidates: list[tuple[str, int | None]] = [(title, year)]

            # AKA splitting: "Original Title AKA Alt Title" → try each part separately
            aka_parts = re.split(r'\bAKA\b', title, flags=re.IGNORECASE)
            if len(aka_parts) > 1:
                for part in aka_parts:
                    pt = part.strip()
                    if pt and pt.lower() != title.lower():
                        candidates.append((pt, year))

            # Folder-name fallback: the parent directory usually has a clean title (+ year)
            if file_path:
                try:
                    clean_path = unquote(str(file_path))
                    # Strip file:// URI schemes to get a plain filesystem path
                    if clean_path.startswith('file:///'):
                        clean_path = clean_path[7:]
                    elif clean_path.startswith('file://'):
                        clean_path = clean_path[5:]
                    folder = os.path.basename(os.path.dirname(clean_path))
                    if folder and folder not in ('.', '..', ''):
                        from ..utils.media_utils import MediaUtils
                        folder_title, folder_year = MediaUtils.parse_movie_filename(folder)
                        # "Season 02", "Movies" or "Anime" isn't a title: without a year, the folder has
                        # to share a word with the file
                        def words(text):
                            return set(re.findall(r"\w{3,}", text.lower()))
                        named = folder_year or words(folder_title or '') & words(title)
                        if sticky_tracks.season_folder(str(file_path)):
                            named = False
                        if folder_title and named and folder_title.lower() not in {c[0].lower() for c in candidates}:
                            candidates.append((folder_title, folder_year))
                except Exception as e:
                    self.logger.debug(f"Folder fallback extraction failed for file_path={file_path!r}: {e}")

            for candidate_title, candidate_year in candidates:
                if candidate_title != title:
                    self.logger.info(f"TMDB movie lookup fallback: title='{candidate_title}' year={candidate_year}")
                result = self._find_best_movie_result(candidate_title, candidate_year)
                if result is not None:
                    best_score, movie = result
                    self.logger.info(
                        f"TMDB movie match: '{movie.get('title')}' "
                        f"(orig: '{movie.get('original_title')}') "
                        f"year={(movie.get('release_date') or '')[:4]} score={best_score:.1f}"
                    )
                    self._last_match_score = best_score
                    movie_info = tmdb.Movies(movie['id']).info()
                    return self._build_embed_from_movie_info(movie_info)

            self.logger.info(f"TMDB movie lookup: no results for title='{title}' (year={year}) after all fallbacks")
            return None
        except Exception as e:
            self.logger.error(f"Error getting movie metadata for title='{title}' year={year}: {e}")
            return None

    def get_tv_metadata(self, title: str, season: int | None = None, year: int | None = None):
        """Get TV show or season metadata from TMDB.

        Args:
            title: Clean TV show title
            season: Optional season number to fetch season-specific info
            year: Optional first air year to disambiguate results
        Returns:
            discord.Embed or None
        """
        if not self.api_key:
            self.logger.warning("No TMDB API key found")
            return None

        try:
            # Normalize title: strip trailing year in parentheses (e.g., "Show (2015)")
            try:
                import re as _re
                match = _re.search(r"\s*\((19|20)\d{2}\)\s*$", title)
                if match and not year:
                    # Extract year from title if not explicitly provided
                    year = int(match.group(0).strip('() '))
                norm_title = _re.sub(r"\s*\((19|20)\d{2}\)\s*$", "", title).strip()
            except Exception:
                norm_title = title
            self.logger.info(f"TMDB TV lookup: title='{norm_title}' year={year} season={season}")
            search = tmdb.Search()
            
            # Try with year first if provided
            if year:
                response = search.tv(query=norm_title, first_air_date_year=year)
                try:
                    res = response.get('results') or []
                    self.logger.info(f"TMDB TV results (with year): count={len(res)} sample={[ (r.get('name') or r.get('original_name')) for r in res[:5] ]}")
                except Exception:
                    pass
                if not response.get('results'):
                    self.logger.info(f"TMDB TV lookup returned no results with year={year}; retrying without year")
                    response = search.tv(query=norm_title)
                    try:
                        res = response.get('results') or []
                        self.logger.info(f"TMDB TV results (no year): count={len(res)} sample={[ (r.get('name') or r.get('original_name')) for r in res[:5] ]}")
                    except Exception:
                        pass
            else:
                response = search.tv(query=norm_title)
                try:
                    res = response.get('results') or []
                    self.logger.info(f"TMDB TV results: count={len(res)} sample={[ (r.get('name') or r.get('original_name')) for r in res[:5] ]}")
                except Exception:
                    pass
                    
            if not response.get('results'):
                self.logger.debug(f"No TV results found for: {norm_title}")
                return None

            best = None
            for item in response['results']:
                fd = item.get('first_air_date') or ''
                item_year = int(fd[:4]) if fd[:4].isdigit() else None
                score = self._compute_title_score(
                    norm_title, item.get('name') or '', item.get('original_name') or '',
                    year, item_year, item.get('popularity', 0.0), item.get('vote_count', 0),
                )
                
                if best is None or score > best[0]:
                    best = (score, item)

            tv = best[1] if best else response['results'][0]
            best_score = best[0] if best else 0.0
            self.logger.info(f"TMDB TV match: '{tv.get('name')}' (orig: '{tv.get('original_name')}') year={(tv.get('first_air_date') or '')[:4]} score={best_score:.1f}")
            
            # Store score for comparison when deciding between movie/TV
            self._last_match_score = best_score

            tv_info = tmdb.TV(tv['id']).info()

            # Build embed
            embed = discord.Embed(
                title=tv_info.get('name') or tv_info.get('original_name'),
                description=tv_info.get('overview') or '',
                color=discord.Color.blue(),
                url=f"https://www.themoviedb.org/tv/{tv_info['id']}"
            )

            if tv_info.get('first_air_date'):
                embed.add_field(name="First Air Date", value=tv_info.get('first_air_date'), inline=True)
            if tv_info.get('vote_average'):
                embed.add_field(name="Rating", value=f"⭐ {tv_info.get('vote_average'):.1f}/10", inline=True)

            # Add genres if available
            if tv_info.get('genres'):
                embed.add_field(name="Genre", value=', '.join([g['name'] for g in tv_info['genres']]), inline=True)
            if language := self._original_language(tv_info):
                embed.add_field(name="Original Language", value=language, inline=True)

            # Season-specific info
            if season is not None:
                try:
                    season_obj = tmdb.TV_Seasons(tv['id'], season).info()
                    # Add episode count and season poster if available
                    eps = season_obj.get('episode_count') or season_obj.get('episodes') and len(season_obj.get('episodes'))
                    if eps:
                        embed.add_field(name=f"Season {season} Episodes", value=str(eps), inline=True)
                    if season_obj.get('poster_path'):
                        embed.set_thumbnail(url=f"https://image.tmdb.org/t/p/w500{season_obj.get('poster_path')}")
                    else:
                        # Fallback to show poster
                        if tv_info.get('poster_path'):
                            embed.set_thumbnail(url=f"https://image.tmdb.org/t/p/w500{tv_info.get('poster_path')}")
                except Exception as e:
                    self.logger.debug(f"Failed to fetch season info for {tv_info.get('name')} season {season}: {e}")
                    if tv_info.get('poster_path'):
                        embed.set_thumbnail(url=f"https://image.tmdb.org/t/p/w500{tv_info.get('poster_path')}")
            else:
                if tv_info.get('poster_path'):
                    embed.set_thumbnail(url=f"https://image.tmdb.org/t/p/w500{tv_info.get('poster_path')}")

            return embed
        except Exception as e:
            self.logger.error(f"Error getting TV metadata for title='{title}' season={season}: {e}")
            return None
