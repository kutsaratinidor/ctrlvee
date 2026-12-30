"""Finding the playlist title a search probably meant: spelling variants, typos and other names."""
import re
from difflib import SequenceMatcher

from ..services.genre_service import _fold

MIN_WORD = 0.75  # How alike two words must be: "colours"/"colors" is 0.92, "red"/"bed" 0.67
MAX_TITLES = 5
_ARTICLES = {"the", "a", "an"}
_NUMBERS = dict(zip(map(str, range(1, 13)), "one two three four five six seven eight nine ten eleven twelve".split()))


def words(text: str) -> list:
    """Lowercase words without accents, apostrophes and articles; "3" and "three" are the same."""
    found = re.findall(r"\w+", re.sub(r"['’`]", "", _fold(text)))
    return [_NUMBERS.get(w, w) for w in found if w not in _ARTICLES] or found


def _alike(word: str, vocabulary) -> dict:
    """{word of the vocabulary: how alike, 0.75 to 1}"""
    matcher, found = SequenceMatcher(autojunk=False), {}
    matcher.set_seq2(word)
    for other in vocabulary:
        matcher.set_seq1(other)
        if matcher.real_quick_ratio() >= MIN_WORD and matcher.quick_ratio() >= MIN_WORD and (ratio := matcher.ratio()) >= MIN_WORD:
            found[other] = ratio
    return found


def closest(query: str, titles: list) -> list:
    """The best of `titles`, [(anything, [its names])], for a search: [(anything, the name that matched)].
    Every word searched has to resemble a word of the same name."""
    wanted = words(query)
    if not wanted:
        return []
    named = [(n, name, set(words(name))) for n, (_, names) in enumerate(titles) for name in names if name]
    vocabulary = set().union(*(have for _, _, have in named))
    alike = [_alike(word, vocabulary) for word in wanted]
    best = {}
    for n, name, have in named:
        fits = [max((close[w] for w in have if w in close), default=0) for close in alike]
        if all(fits):
            score = sum(len(w) * fit for w, fit in zip(wanted, fits)) / sum(map(len, wanted))
            score -= 0.02 * max(0, len(have) - len(wanted))  # Prefer titles without much else in them
            if n not in best or score > best[n][0]:
                best[n] = (score, name)
    ranked = sorted(best, key=lambda n: -best[n][0])
    return [(titles[n][0], best[n][1]) for n in ranked[:MAX_TITLES]]
