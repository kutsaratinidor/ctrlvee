"""The /wrapped recap drawn as a movie poster: the watching style (or the month or year) is the
film's title, the top titles' posters are its artwork, and the numbers are its credits. TV
shows get a poster of their own, "On TV"."""
import io
import logging
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

logger = logging.getLogger(__name__)

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
W, H, MARGIN, GAP = 1080, 1600, 56, 6  # 27:40, a cinema one-sheet
TOP_TITLES = 5
TITLE_WIDTH = 100  # The title font's normal letter width, on its 50-150 axis
MIN_STRIP = 172  # Narrower than this, a strip's label doesn't fit
BLACK, WHITE = (20, 16, 24), (255, 255, 255)
DEFAULT_INKS = ((184, 164, 255), BLACK)
INKS = {  # title: (background, text)
    "On TV": ((44, 26, 84), WHITE),
    "The Newcomer": ((150, 222, 190), BLACK),
    "The Binge-Watcher": ((38, 70, 230), WHITE),
    "The Finisher": ((255, 184, 0), BLACK),
    "The Sampler": ((255, 150, 196), BLACK),
    "The Time Traveler": ((0, 112, 84), WHITE),
    "The Regular": ((205, 40, 32), WHITE),
}
_lock = threading.Lock()  # The cached fonts can't be used by two renders at once


@lru_cache(maxsize=256)
def _font(name: str, size: int, weight: int, width: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(FONTS / f"{name}.ttf"), size)
    axes = {b"Weight": weight, b"Width": width}
    font.set_variation_by_axes([axes[axis["name"]] for axis in font.get_variation_axes()])
    return font


def _text(size: int, weight: int = 500, width: int = 88):
    return _font("Archivo", size, weight, width)


def _title(size: int, width: int):
    return _font("Anybody", size, 900, width)


@lru_cache(maxsize=4096)
def _has_glyph(char: str) -> bool:
    def drawn(font, c):
        mask = font.getmask(c)
        return mask.size, bytes(mask)
    return all(drawn(font, char) != drawn(font, "\uffff") for font in (_text(40), _title(40, 100)))


def printable(text: str, fallback: str) -> str:
    """`text` without what the fonts can't draw (emoji, most non-Latin scripts), or `fallback`
    when no letters or digits are left. Styled letters such as "𝓐𝓷𝓷" become plain ones."""
    def ok(c):
        return c.isspace() or (c.isprintable() and _has_glyph(c))
    text = unicodedata.normalize("NFC", text or "")
    with _lock:
        drawn = ["".join(p if ok(p) else " " for p in ([c] if ok(c) else unicodedata.normalize("NFKC", c))) for c in text]
    words = "".join(drawn).split()
    if any(d.isspace() and not c.isspace() for c, d in zip(text, drawn)):
        # Something was dropped, so loose marks at the ends are what's left of a decoration
        while words and not any(c.isalnum() for c in words[-1]):
            words.pop()
        while words and not any(c.isalnum() for c in words[0]):
            words.pop(0)
    kept = " ".join(words)
    return kept if any(c.isalnum() for c in kept) else fallback


def _gap(font) -> float:
    """Extra room after each space: Archivo's word gaps close up at narrow widths. Measured rather
    than a hair space, which the font lacks and Pillow without Raqm (Windows) draws as a box."""
    return font.size / 16


def _length(text: str, font) -> float:
    return font.getlength(text) + text.count(" ") * _gap(font)


def _put(draw, x: float, y: float, text: str, ink, font) -> None:
    """Draw a line of text with its baseline at `y`."""
    for word in text.split(" "):
        draw.text((x, y), word, ink, font, anchor="ls")
        x += font.getlength(f"{word} ") + _gap(font)


def _wrap(text: str, font, room: float, most: int) -> list:
    """`text` in up to `most` lines, ending in … when it doesn't fit."""
    def length(line):
        return _length(line, font)
    lines = [""]
    for word in text.split():
        trial = f"{lines[-1]} {word}".strip()
        if length(trial) <= room or not lines[-1]:
            lines[-1] = trial
        else:
            lines.append(word)
    cut = len(lines) > most
    lines = lines[:most]
    for i, line in enumerate(lines):
        if length(line) > room or (cut and i == most - 1):
            while line and length(line + "…") > room:
                line = line[:-1]
            lines[i] = line.rstrip() + "…"
    return lines


def _title_rows(title: str) -> list:
    """One line for a short title, else two of about even length, the longer first."""
    breaks = [m.end() for m in re.finditer(r"[ -]", title)]
    if len(title) <= 13 or not breaks:
        return [title]
    def longest(i):
        return max(len(title[:i].rstrip()), len(title[i:]))
    even = min(map(longest, breaks))
    at = max(i for i in breaks if longest(i) <= even + 1)
    return [title[:at].rstrip(), title[at:]]


def _tracking(width: int) -> float:
    """How much closer to set the title's letters, as a share of the font size. Condensed ones
    already sit close, so only the normal width is tightened."""
    return 0.022 if width == TITLE_WIDTH else 0


def _tracked(draw, x, y, text: str, ink, font, tracking: float) -> None:
    for i, char in enumerate(text):
        at = font.getlength(text[:i + 1]) - font.getlength(char) - i * font.size * tracking
        draw.text((x + at, y), char, ink, font, anchor="ls")


def _title_font(draw, rows: list) -> tuple:
    """(font, tracking): one font for the whole title, as large as fits its longest line. Every
    poster gets the same letter shapes; only a name too long for them is condensed."""
    def fits(size, width):
        tight = size * _tracking(width)
        return all(draw.textlength(row, _title(size, width)) - (len(row) - 1) * tight <= W - 2 * MARGIN for row in rows)
    most = 260 if len(rows) == 1 else 200
    for width in (TITLE_WIDTH, 75, 50):
        size = next((s for s in range(most, 135, -5) if fits(s, width)), None)
        if size:
            return _title(size, width), _tracking(width)
    return _title(next((s for s in range(135, 40, -5) if fits(s, 50)), 40), 50), 0


def strip_widths(seconds: list) -> list:
    """Pixel widths for the artwork strips by share of the hours, none under MIN_STRIP."""
    room = W - GAP * (len(seconds) - 1)
    # Strips that would come out too thin get the minimum; the rest share what's left
    thin = set()
    while True:
        wide = [i for i in range(len(seconds)) if i not in thin]
        left, total = room - MIN_STRIP * len(thin), sum(seconds[i] for i in wide)
        new = {i for i in wide if left * seconds[i] / total < MIN_STRIP}
        if not new:
            break
        thin |= new
    ends, at = [0], 0.0
    for i, sec in enumerate(seconds):
        at += MIN_STRIP if i in thin else left * sec / total
        ends.append(round(at))
    return [b - a for a, b in zip(ends, ends[1:])]


def _download(url: str | None):
    if not url:
        return None
    try:
        response = requests.get(url.replace("/w500/", "/w780/"), timeout=5)
        response.raise_for_status()
        return Image.open(io.BytesIO(response.content)).convert("RGB")
    except (requests.RequestException, OSError) as e:
        logger.warning(f"Poster download failed for {url}: {e}")
        return None


def hours_text(seconds: int) -> str:
    # From 9.95, which would round to "10.0" beside another title's "10"
    return f"{seconds / 3600:,.0f}" if seconds >= 35820 else f"{seconds / 3600:.1f}"


def render(lead: str, title: str, tagline: str, credits: list, extras: list, footer: str,
           heading: str, top: list, hours: dict | None = None) -> bytes:
    """PNG poster reading "`lead` `title`", e.g. "Ann is" "The Finisher".

    credits: up to three (label, value, detail); a detail of None draws `hours` ({hour: seconds}).
    extras: short sentences, as many as fit on one line. top: (name, seconds, poster URL or None),
    under `heading`.
    Raises ValueError when no poster could be loaded, since they are the artwork.
    """
    started = time.perf_counter()
    top = top[:TOP_TITLES]
    with ThreadPoolExecutor(max_workers=TOP_TITLES) as pool:
        posters = list(pool.map(_download, [url for _, _, url in top]))
    if not any(posters):
        raise ValueError("no posters to draw")
    with _lock:
        image = _draw(lead, title, tagline, credits, extras, footer, heading, top, posters, hours or {})
    out = io.BytesIO()
    image.save(out, "PNG")
    logger.info(f"Wrapped poster rendered in {(time.perf_counter() - started) * 1000:.0f} ms ({out.tell() // 1024} KB)")
    return out.getvalue()


def _draw(lead, title, tagline, credits, extras, footer, heading, top, posters, hours) -> Image.Image:
    ground, ink = INKS.get(title, DEFAULT_INKS)
    soft = tuple((2 * g + i) // 3 for g, i in zip(ground, ink))
    image = Image.new("RGB", (W, H), ground)
    draw = ImageDraw.Draw(image)
    room = W - 2 * MARGIN

    # Built up from the bottom, so the artwork gets all the height that's left
    y = H - MARGIN
    _put(draw, MARGIN, y, footer, ink, _text(32, 600))
    line = ""
    for extra in extras:
        if _length(f"{line} {extra}".strip(), _text(32, 600)) <= room:
            line = f"{line} {extra}".strip()
    y -= 56
    _put(draw, MARGIN, y, line, ink, _text(32, 600))

    y -= 244
    column = room / 3
    for i, (label, value, detail) in enumerate(credits):
        x, wide = MARGIN + i * column, column - 30
        _put(draw, x, y + 22, label, ink, _text(32))
        value_font = _text(44, 800, 75)
        _put(draw, x, y + 76, _wrap(value, value_font, wide, 1)[0], ink, value_font)
        if detail is None:
            most, step = max(hours.values()), wide / 24
            peak = max(hours, key=hours.get)
            for hour in range(24):
                bar = max(2, hours.get(hour, 0) / most * 66)
                left = x + hour * step
                draw.rectangle((left, y + 172 - bar, left + step - 4, y + 172), ink if hour == peak else soft)
        else:
            for n, text in enumerate(_wrap(detail, _text(32), wide, 2)):
                _put(draw, x, y + 126 + n * 38, text, ink, _text(32))

    y -= 46
    if tagline:
        _put(draw, MARGIN, y, tagline, ink, _text(44, 600, 80))
        y -= 62
    rows = _title_rows(title)
    font, tracking = _title_font(draw, rows)
    y -= max(0, draw.textbbox((0, 0), rows[-1], font, anchor="ls")[3] - 8)  # keep a descender off the line underneath
    top_edge = None
    for row in reversed(rows):
        left, above, _, below = draw.textbbox((0, 0), row, font, anchor="ls")
        if top_edge is not None:  # the line above, with its descenders clear of this one
            y = min(y - round(font.size * 0.88), top_edge - below - 8)
        _tracked(draw, MARGIN - left, y, row, ink, font, tracking)
        top_edge = y + above
    y = top_edge - 24
    lead_font = _text(52, 700)
    _put(draw, MARGIN, y - 6, _wrap(lead, lead_font, room, 1)[0], ink, lead_font)
    y -= 92

    # Artwork: strips as wide as their share of the hours, each labelled underneath
    name_font, x, strips = _text(32, 600, 68), 0, []
    for (name, seconds, _), width in zip(top, strip_widths([seconds for _, seconds, _ in top])):
        left = max(MARGIN, x + 4)
        strips.append((x, width, left, seconds, _wrap(name, name_font, x + width - left - 12, 3)))
        x += width + GAP
    bottom = y - 124 - 35 * max(len(lines) for *_, lines in strips)
    _put(draw, MARGIN, bottom + 42, heading, ink, _text(32, 600))
    for (x, width, left, seconds, lines), poster in zip(strips, posters):
        if poster:
            image.paste(ImageOps.fit(poster, (width, bottom), Image.Resampling.LANCZOS, centering=(0.5, 0.35)), (x, 0))
        else:
            draw.rectangle((x, 0, x + width - 1, bottom - 1), soft)
        _put(draw, left, bottom + 92, f"{hours_text(seconds)} h", ink, _text(44, 800, 75))
        for n, text in enumerate(lines):
            _put(draw, left, bottom + 134 + n * 35, text, ink, name_font)
    return image
