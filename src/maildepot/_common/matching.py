"""Compare names without regard to case and accents."""

from __future__ import annotations

import fnmatch
import unicodedata


def fold_text(text: str) -> str:
    """Return `text` for comparing without regard to case and accents.

    `İ` and `I` fold to `i`, and so does the dotless `ı`; accents are dropped,
    so that a search for `cagri` finds `Çağrı` and `istanbul` finds
    `İSTANBUL`. The search index folds text the same way.
    """
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    kept: list[str] = []
    for character in decomposed:
        if not unicodedata.combining(character):
            kept.append(character)
    return "".join(kept)


def matches_any(value: str, patterns: tuple[str, ...]) -> bool:
    """Return whether a name is like one of `patterns`, or there are none."""
    if not patterns:
        return True
    folded = fold_text(value)
    for pattern in patterns:
        if fnmatch.fnmatchcase(folded, fold_text(pattern)):
            return True
    return False
