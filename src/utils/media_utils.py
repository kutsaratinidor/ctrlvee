from typing import Optional, Tuple
import os
import re
from urllib.parse import unquote

class MediaUtils:
    @staticmethod
    def extract_edition_tag(filename: str) -> Optional[str]:
        """Extract a movie edition tag like {edition-IMAX} from a filename.

        Returns the cleaned edition name or None if no tag is found.
        """
        try:
            basename = os.path.basename(filename)
            match = re.search(r"\{edition-([^}]+)\}", basename, flags=re.IGNORECASE)
            if not match:
                return None
            raw = match.group(1).strip()
            if not raw:
                return None
            # Normalize separators while preserving original casing
            cleaned = re.sub(r"[._]+", " ", raw)
            cleaned = cleaned.replace("-", " ")
            cleaned = " ".join(cleaned.split())
            return cleaned or None
        except Exception:
            return None

    @staticmethod
    def get_media_duration(item) -> int | str | None:
        """Try to extract duration (in seconds) from a VLC playlist item (Element). Returns int, 'Loading...', or None."""
        import logging
        logger = logging.getLogger(__name__)
        # Try attribute first
        dur_attr = item.get('duration')
        logger.debug(f"VLC item duration attribute: {dur_attr}")
        if dur_attr:
            try:
                seconds = int(dur_attr)
                if seconds > 0:
                    return seconds
                elif seconds == 0:
                    return 'Loading...'
            except Exception as e:
                logger.debug(f"Error parsing duration attribute: {e}")
        # Try child element
        dur_elem = item.find('duration')
        logger.debug(f"VLC item duration element: {getattr(dur_elem, 'text', None)}")
        if dur_elem is not None and dur_elem.text:
            try:
                seconds = int(dur_elem.text)
                if seconds > 0:
                    return seconds
                elif seconds == 0:
                    return 'Loading...'
            except Exception as e:
                logger.debug(f"Error parsing duration element: {e}")
        return None

    _probed_durations: dict = {}

    @staticmethod
    def probe_duration(uri: str | None, timeout_ms: int = 2000) -> int | None:
        """Read a file's runtime (seconds) by parsing it locally with libvlc.

        For playlist entries VLC hasn't parsed yet. Successful results are cached
        per URI; failures (no libvlc, unreachable file, timeout) return None and
        are retried next time.
        """
        if not uri:
            return None
        cached = MediaUtils._probed_durations.get(uri)
        if cached:
            return cached
        try:
            import time
            import vlc
            media = vlc.Media(uri)
            flags = vlc.MediaParseFlag(vlc.MediaParseFlag.local.value | vlc.MediaParseFlag.network.value)
            media.parse_with_options(flags, timeout_ms)
            deadline = time.monotonic() + timeout_ms / 1000 + 0.5
            # Blocks up to timeout_ms on slow shares; callers run this off the event loop (asyncio.to_thread)
            while media.get_parsed_status() == 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            ms = media.get_duration()
            media.release()
        except Exception:
            return None
        if ms and ms > 0:
            MediaUtils._probed_durations[uri] = ms // 1000
            return ms // 1000
        return None

    @staticmethod
    def resolve_duration(item) -> int | None:
        """Runtime in seconds from VLC's playlist entry, else by probing the file."""
        duration = MediaUtils.get_media_duration(item)
        if isinstance(duration, int):
            return duration
        return MediaUtils.probe_duration(item.get('uri'))

    @staticmethod
    def _strip_brackets(name: str) -> str:
        """Pre-clean a filename stem for title/year parsing.

        - Keeps a bracketed year as a plain token: "Title [1988]" -> "Title 1988"
        - Drops other [bracketed] tracker/release tags and {curly} Radarr ID tags
        - Drops a parenthesized non-Latin alternate title: "Red Sorghum (紅高粱)" -> "Red Sorghum",
          unless that would leave no Latin title to search with
        """
        name = re.sub(r'\[\s*((?:19|20)\d{2})\s*\]', r' \1 ', name)
        name = re.sub(r'\[[^\]]*\]', ' ', name)
        name = re.sub(r'\{[^}]*\}', ' ', name)  # Radarr's {imdb-tt…} / {tmdb-…} tags
        without_alt = re.sub(r'\(\s*[^\x00-\x7F()]+\s*\)', ' ', name)
        if re.search(r'[A-Za-z]', without_alt):
            name = without_alt
        return name

    @staticmethod
    def parse_movie_filename(filename: str) -> Tuple[str, Optional[int]]:
        """Parse a movie filename into a clean title and optional release year.
        
        This aims to be conservative about treating a 4-digit number as a year:
        - Prefer the rightmost 4-digit year token among candidates between 1900-2099
        - If the only 4-digit token is the first token (e.g. "1917") and there are no
          other year candidates, treat it as the title (year=None)
        - Stop title collection at the detected year or the first noise token (e.g. 1080p, BluRay)
        
        Args:
            filename: A path or filename for a movie file.
        Returns:
            (title, year) where title is cleaned for searching and year is an int or None
        """
        basename = os.path.basename(filename)
        basename = unquote(basename)

        # Remove only known video extensions (avoid splitext confusion with scene tags like [eztv.re]).
        name = re.sub(r'(?i)\.(mkv|mp4|avi|mov|m4v|ts|m2ts|wmv|flv|webm)$', '', basename)

        name = MediaUtils._strip_brackets(name)

        # Normalize separators and remove brackets to simplify tokenization
        normalized = name.replace('.', ' ').replace('_', ' ')
        normalized = re.sub(r'[\(\)]', ' ', normalized)
        # Remove trailing release-group style suffixes like "-iKA" after normalization.
        normalized = re.sub(r'\s*[-–]\s*[A-Za-z0-9]{2,}$', ' ', normalized)
        normalized = ' '.join(normalized.split())

        tokens = re.split(r"[\s\-]+", normalized)
        ltokens = [t.lower() for t in tokens]

        def is_year_token(tok: str) -> bool:
            return tok.isdigit() and len(tok) == 4 and 1900 <= int(tok) <= 2099

        # Known noise detectors
        source_tokens = {
            'bluray', 'brrip', 'bdrip', 'webrip', 'web', 'webdl', 'web-dl', 'dvdrip', 'hdtv',
            'remux', 'hdrip', 'cam', 'tc', 'ts'
        }
        codec_tokens = {'x264', 'x265', 'h264', 'h265', 'hevc', 'av1'}
        audio_tokens = {
            'dd', 'dd5', 'dd51', 'ddp', 'ddp5', 'ddp51', 'dts', 'dtshd', 'aac', 'opus', 'truehd', 'atmos'
        }
        tag_tokens = {
            'proper', 'repack', 'extended', 'theatrical', 'directors', 'director', 'cut', 'imax',
            'hdr', 'hdr10', 'dv', 'dolby', 'vision', 'sdr',
            # hardcoded subs markers
            'hc', 'hardsub', 'hardsubs', 'hardcoded', 'hcsubs', 'hcsub', 'hcsubbed'
        }

        def is_resolution(tok: str) -> bool:
            return bool(re.match(r'^\d{3,4}p$', tok)) or tok in {'uhd', '4k', '1080', '720', '480'}

        def is_noise(tok: str) -> bool:
            t = tok.lower()
            return (
                is_resolution(t) or
                t in source_tokens or
                t in codec_tokens or
                t in audio_tokens or
                t in tag_tokens or
                bool(re.match(r'^[\w-]+$' , t)) and t.startswith('rarbg')
            )

        # Find candidate year positions (prefer the rightmost one)
        year_positions = [i for i, tok in enumerate(tokens) if is_year_token(tok)]
        year_idx: Optional[int] = None
        year_val: Optional[int] = None

        if year_positions:
            # Special case: only one year and it's the first token -> treat as title token, not year
            if len(year_positions) == 1 and year_positions[0] == 0:
                year_idx = None
                year_val = None
            else:
                year_idx = year_positions[-1]
                try:
                    year_val = int(tokens[year_idx])
                except Exception:
                    year_val = None

        # Determine where the meaningful title likely ends
        stop_idx = len(tokens)
        if year_idx is not None:
            stop_idx = min(stop_idx, year_idx)
        else:
            for i, tok in enumerate(tokens):
                if is_noise(tok):
                    stop_idx = i
                    break

        # Build title tokens and drop known noise (providers, codecs, tags like HC) even before the year
        title_tokens = [tok for tok in tokens[:stop_idx] if tok and not is_noise(tok)]
        # If we ended up with no tokens (e.g., title started with a year-only token), fallback to the first token
        if not title_tokens and tokens:
            title_tokens = [tokens[0]]

        title = ' '.join(title_tokens)
        # Final cleanup: remove extra spaces and stray dashes/underscores
        title = ' '.join(title.split())

        return title, year_val
    @staticmethod
    def clean_movie_title(filename: str) -> str:
        """Clean up movie filename to get a searchable title
        
        Args:
            filename: The filename to clean
            
        Returns:
            Cleaned movie title suitable for searching
        """
        # Reuse the more robust parser and return only the title part
        title, _year = MediaUtils.parse_movie_filename(filename)
        return title

    @staticmethod
    def parse_tv_filename(filename: str) -> Tuple[Optional[str], Optional[int], Optional[int], Optional[int]]:
        """Parse a TV episode filename into (series_title, season, episode, year).

        Handles common scene patterns like:
        - Show.Name.S02E03.1080p...
        - Show Name - S02E03 - ...
        - Show Name 2x03 ...
        - Show.Name.2023.S02E03...
        - Season folders: parent directory 'Season 2'
        
        Returns:
            Tuple of (series_title, season, episode, year) where year is extracted if present
        """
        base = os.path.basename(filename)
        base = unquote(base)

        # Remove only known video extensions (avoid splitext() confusion with scene tags like [eztv.re]).
        name = re.sub(r'(?i)\.(mkv|mp4|avi|mov|m4v|ts|m2ts|wmv|flv|webm)$', '', base)

        name = MediaUtils._strip_brackets(name)
        work = name.replace('.', ' ').replace('_', ' ')
        work = re.sub(r'\s+', ' ', work).strip()
        
        # Season/Episode patterns
        m = re.search(r'(?i)\bS(\d{1,2})E(\d{1,2})\b', work)
        if not m:
            m = re.search(r'(?i)\b(\d{1,2})x(\d{1,2})\b', work)
        season = int(m.group(1)) if m else None
        episode = int(m.group(2)) if m else None

        # Extract title segment before episode marker (if present) to avoid release-group tail pollution.
        title_segment = work[:m.start()].strip() if m else work

        # Extract year if present (4-digit year between 1900-2099), from title segment only.
        year_match = re.search(r'\b(19|20)\d{2}\b', title_segment)
        year = int(year_match.group(0)) if year_match else None

        # Remove season/episode token and common noise to extract series name
        work = title_segment
        # Remove year from series name
        if year_match:
            left = work[:year_match.start()].strip()
            right = work[year_match.end():].strip()
            work = f"{left} {right}".strip()
        # Drop release noise similar to movie cleaning
        work = re.sub(r'\s*\b(480|576|720|1080|2160|4320)p\b', ' ', work, flags=re.IGNORECASE)
        work = re.sub(r'\b(?:web(?:-?dl|-?rip)?|bluray|brrip|bdrip|hdrip|hdtv|dvdrip|remux)\b', ' ', work, flags=re.IGNORECASE)
        work = re.sub(r'\b(?:x?26[45]|h\.?26[45]|hevc|av1|xvid)\b', ' ', work, flags=re.IGNORECASE)
        work = re.sub(r'\b(?:nf|amzn|atvp|dsnp|hulu|max|hbo)\b', ' ', work, flags=re.IGNORECASE)
        # Remove trailing release-group style suffixes (e.g., -iKA)
        work = re.sub(r'\s*[-–]\s*[A-Za-z0-9]{2,}$', ' ', work)
        # Drop brackets emptied by the removals above, e.g. "Show (2023)" -> "Show ( )"
        work = re.sub(r'\(\s*\)', ' ', work)
        work = re.sub(r'\s+', ' ', work).strip()
        # Cleanup trailing separators like '-' or '–'
        work = re.sub(r'[\-–]+\s*$', '', work).strip()

        series = work if work else None
        return series, season, episode, year

    @staticmethod
    def get_media_icon(filename):
        """Get appropriate icon for media file type"""
        name = filename.lower()
        if name.endswith(('.mp4', '.mkv', '.avi', '.mov')):
            return '🎬'  # Movie
        elif name.endswith(('.mp3', '.wav', '.flac', '.m4a')):
            return '🎵'  # Music
        return '📄'  # Default

    @staticmethod
    def format_time(seconds: int) -> str:
        """Format time in seconds to HH:MM:SS
        
        Args:
            seconds: Number of seconds
            
        Returns:
            Formatted time string in HH:MM:SS format
        """
        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        seconds = seconds % 60
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        
    @staticmethod
    def clean_filename_for_display(filename: str, max_length: int = 50) -> str:
        """Clean up filename for display in Discord messages
        
        Args:
            filename: Original filename
            max_length: Maximum length of cleaned filename
            
        Returns:
            Cleaned filename suitable for display
        """
        basename = os.path.basename(filename)
        # Only real video extensions: splitext would cut "V.H.S" to "V.H" when there is none
        name = re.sub(r'(?i)\.(mkv|mp4|avi|mov|m4v|ts|m2ts|wmv|flv|webm)$', '', basename)

        # Precompiled regex patterns (module-level caching via function attributes)
        if not hasattr(MediaUtils, '_DISPLAY_REGEX'):
            MediaUtils._DISPLAY_REGEX = {
                'year': re.compile(r'\b(19|20)\d{2}\b'),
                'brackets': re.compile(r'\s*[\(\[\{][^\)\]\}]*[\)\]\}]\s*'),
                'resolution': re.compile(r'\b(?:480|576|720|1080|2160|4320)p\b|\b(?:4k|uhd)\b', re.IGNORECASE),
                'source': re.compile(r'\b(?:web(?:-?dl|-?rip)?|bluray|brrip|bdrip|hdrip|hdtv|dvdrip|remux)\b', re.IGNORECASE),
                'provider': re.compile(r'\b(?:amzn|dsnp|dsny|nf|netflix|hulu|hbo|hmax|max|atvp|atv|apple|disney|paramount|pmnt|peacock)\b', re.IGNORECASE),
                'audio': re.compile(r'\b(?:ddp?\d(?:\.\d)?|dts(?:-?hd)?|aac(?:\d(?:\.\d)?)?|opus|truehd|atmos)\b', re.IGNORECASE),
                'codec': re.compile(r'\b(?:x?26[45]|h\.?26[45]|hevc|av1|xvid)\b', re.IGNORECASE),
                'hdr': re.compile(r'\b(?:hdr10\+?|hdr|dv|dolby\s*vision|sdr)\b', re.IGNORECASE),
                'tags': re.compile(r'\b(?:proper|repack|remux|extended|theatrical|director(?:\'s)?\s*cut|unrated|uncut|imax|limited|internal|readnfo|hc|hardsubs?|hardcoded|hcsubs?)\b', re.IGNORECASE),
                'lang': re.compile(r'\b(?:multi|vostfr|french|truefrench|subfrench|ger|deu|nl|eng|en|ita|esp|castellano|latino|ptbr|por|rus|hindi)\b', re.IGNORECASE),
                'site': re.compile(r'\b(?:yts|yify|rarbg|evo|fgt|sparks|ntg|tgx|etrg|galaxyrg|ganool|msd|ettv|eztv)\b', re.IGNORECASE),
                'group_suffix': re.compile(r'-[A-Za-z0-9]+$'),
                'numseq': re.compile(r'\s+\d+\s+\d+\s+\d+'),
                'episode': re.compile(r'\bS\d{1,2}E\d{1,2}\b', re.IGNORECASE),
            }

        RX = MediaUtils._DISPLAY_REGEX

        # Pre-remove tricky combos on the raw name before replacing separators
        pre = name
        # Remove WEB-DL / WEBRip variants even with separators
        pre = re.sub(r'(?i)\bWEB(?:[-_\. ]?DL|[-_\. ]?RIP)\b', ' ', pre)
        # Remove HC / hardsub indicators
        pre = re.sub(r'(?i)\bHC(?:SUBS?|SUBBED)?\b', ' ', pre)
        pre = re.sub(r'(?i)\bHARD(?:-?SUBS?|CODED)\b', ' ', pre)
        # Remove audio like DDP5.1, DDP.5.1, or DDP5 1
        pre = re.sub(r'(?i)\bDDP?[\.\s]?\d(?:[\.\s]?\d)?\b', ' ', pre)
        # Remove AAC2.0 variants before they split into 'AAC2' and '0'
        pre = re.sub(r'(?i)\bAAC(?:[\._\s]?\d(?:[\._\s]?\d)?)\b', ' ', pre)
        # Remove codec like H.264 / H 264 / H264
        pre = re.sub(r'(?i)\bH(?:[\._\s-]?26[45])\b', ' ', pre)
        pre = re.sub(r'(?i)\b(?:x?26[45]|HEVC|AV1)\b', ' ', pre)
        # Keep dotted initialisms (V.H.S, S.W.A.T., L.A.) whole: shield their dots from the
        # separator split below, so the letters aren't scattered or dropped as noise
        pre = re.sub(r'\b(?:[A-Za-z]\.)+[A-Za-z]\b\.?', lambda m: m.group(0).replace('.', '\x00') + ' ', pre)

        # Normalize separators for tokenization (keep hyphens so -GROUP is intact)
        work = pre.replace('.', ' ').replace('_', ' ')

        # Pull out and preserve year
        year = None
        ym = RX['year'].search(work)
        if ym:
            year = ym.group(0)
            work = RX['year'].sub('', work)

        # Drop bracketed segments like [YTS], (1080p), etc.
        work = RX['brackets'].sub(' ', work)

        # Tokenize and filter out noise tokens
        raw_tokens = re.split(r'\s+', work)
        tokens = []
        for t in raw_tokens:
            if not t:
                continue
            lt = t.lower()
            # Numeric-only tokens: keep if they're likely part of the title
            if t.isdigit():
                # Drop resolutions and stray zero from audio patterns
                if t in {'480','576','720','1080','2160','4320'} or t == '0':
                    continue
                tokens.append(t)
                continue
            # Keep TV episode SxxExx tokens intact
            if RX['episode'].match(t):
                tokens.append(t)
                continue
            # Filter tokens matching noise categories
            if (
                RX['resolution'].match(t) or
                RX['source'].match(t) or
                RX['provider'].match(t) or
                RX['audio'].match(t) or
                RX['codec'].match(t) or
                RX['hdr'].match(t) or
                RX['tags'].match(t) or
                RX['lang'].match(t) or
                RX['site'].match(t)
            ):
                continue
            # Drop obvious release/scene leftover tokens
            if lt in {'webrip', 'webdl', 'bluray', 'hdrip', 'hdtv', 'dvdrip', 'proper', 'repack', 'remux'}:
                continue
            tokens.append(t)

        cleaned = ' '.join(tokens)
        # Remove trailing release group suffix like -RARBG
        cleaned = RX['group_suffix'].sub('', cleaned)
        # Remove number sequences
        cleaned = RX['numseq'].sub(' ', cleaned)
        # Collapse spaces, then restore the initialisms' dots
        cleaned = ' '.join(cleaned.split()).replace('\x00', '.')

        # Add year back if found
        if year:
            cleaned = f"{cleaned} ({year})"

        # Truncate if too long
        if len(cleaned) > max_length:
            cleaned = cleaned[:max_length-3] + "..."

        return cleaned
