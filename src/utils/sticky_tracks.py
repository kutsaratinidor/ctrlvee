"""Matching an audio or subtitle choice from one episode to the tracks of the next."""
import os
import re
from urllib.parse import unquote

from .media_utils import MediaUtils

OFF = "off"  # A subtitle choice of no subtitles

# "Show - 05", "Show - 05v2", "Show E05", "Show Episode 5", "Show S21E1084": anime numbering
# that parse_tv_filename doesn't read as an episode
_EPISODE = re.compile(r"(?i)^(?P<title>.+?)\s*(?:\s-\s*|\bS(?P<season>\d{1,2})\s*E|\bE(?:p(?:isode)?)?[\s.]*)(?P<episode>\d{1,4})(?:v\d)?\b(?!p)")
_SEASON_FOLDER = re.compile(r"(?i)^(?:(?:season|series|s)[\s._-]*(\d{1,2})|specials?)$")
# Tracks that share a language with the real one but aren't a substitute for it
_PARTIAL = re.compile(r"(?i)\b(signs?|songs?|forced|commentary|s&s)\b")


def parse_episode(raw: str | None) -> tuple | None:
    """(series, season or None, episode, year or None) from a playlist uri or name; None for movies."""
    base = os.path.basename(unquote(raw or ""))
    title, season, episode, year = MediaUtils.parse_tv_filename(base)
    if not episode:
        name = re.sub(r"[._]", " ", MediaUtils._strip_brackets(base)).strip()
        numbered = _EPISODE.match(name)
        if not numbered:
            return None
        year = re.search(r"\((19\d{2}|20\d{2})\)", numbered["title"])
        title = re.sub(r"\((?:19|20)\d{2}\)", "", numbered["title"])
        season, episode = numbered["season"] and int(numbered["season"]), int(numbered["episode"])
        year = int(year[1]) if year else None
    title = " ".join((title or "").split())
    return (title, season, episode, year) if title else None


def season_folder(uri: str | None) -> tuple | None:
    """(series folder, season) for a file in ".../Show/Season 02/", season 0 for specials; None elsewhere."""
    folders = unquote(uri or "").replace("\\", "/").split("/")[:-1]
    found = _SEASON_FOLDER.match(folders[-1].strip()) if folders else None
    return (folders[-2] if len(folders) > 1 else "", int(found[1] or 0)) if found else None


def sure_episode(name: str | None, uri: str | None = None) -> tuple | None:
    """parse_episode() for a file that's certainly an episode: S01E02, a Season folder, or a name ending
    in anime numbering ("Show - 05"). None for "Halloween - 20 Years Later (1998)" or "Rocky - 2"."""
    for raw in filter(None, (name, uri)):
        found = parse_episode(raw)
        base = re.sub(r"(?i)\.(mkv|mp4|avi|mov|m4v|ts|m2ts|wmv|flv|webm)$", "", os.path.basename(unquote(raw)))
        # Without tags like "(1080p)" at the end; a year there means a movie
        bare = re.sub(r"(?:\s*\((?!(?:19|20)\d{2}\))[^()]*\))+$", "", MediaUtils._strip_brackets(base).strip())
        ending = re.search(r"\b(?!(?:19|20)\d{2}\b)\d{2,4}(?:v\d)?$", bare)
        if found and (ending or season_folder(uri) or MediaUtils.parse_tv_filename(base)[2]):
            return found
    return None


def show_key(raw: str | None) -> str | None:
    """The series a playlist uri or name belongs to; None for movies, whose tracks aren't kept."""
    found = parse_episode(raw)
    return re.sub(r"\W+", " ", found[0].lower()).strip() or None if found else None


def remember(track: dict, tracks: list) -> dict:
    """What identifies `track`, one of `tracks`, in another file."""
    return {
        "name": track.get("name") or "",
        "language": (track.get("language") or "").lower(),
        "partial": _is_partial(track),
        "position": tracks.index(track),
        "count": len(tracks),
    }


def _is_partial(track: dict) -> bool:
    return bool(_PARTIAL.search(track.get("description") or track.get("name") or ""))


def match(saved: dict, tracks: list) -> dict | None:
    """The track of a new episode that best fits a remembered one: the same name, else the same
    language and kind (signs-only never stands in for full subtitles), else, when the files don't
    name languages, the same position. None leaves VLC's own pick."""
    def nearest(candidates):
        return min(candidates, key=lambda t: abs(tracks.index(t) - saved["position"]), default=None)

    same = nearest([t for t in tracks if (t.get("name") or "") == saved["name"]])
    if saved["language"]:
        return same or nearest([
            t for t in tracks
            if (t.get("language") or "").lower() == saved["language"] and _is_partial(t) == saved["partial"]
        ])
    # Without a language, equal names are often just "Stream 2"
    if len(tracks) == saved["count"] and not tracks[saved["position"]].get("language"):
        return tracks[saved["position"]]
    return same
