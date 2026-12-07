"""Keyword matching shared by the Memory Aid dots, auto-assign and the
assignment dialog, so they can never disagree about which project a window
belongs to.  Qt-free so it can be unit-tested anywhere."""

import re
from typing import Iterable, Optional

_ALL_DIGITS = re.compile(r"[0-9]+")
_PREFIXED_NUMBER = re.compile(r"[A-Za-z]+[-_ ]?([0-9]{4,})")


def keyword_in_text(kw: str, text: str) -> bool:
    """True if *kw* occurs in *text* (both already lower-case).

    Purely numeric keywords (e.g. "2607") must not be part of a longer
    number, so "2607" matches "2607 Arboricultural..." but not "12607" or
    "26071".  Everything else is a plain substring match.
    """
    if not kw:
        return False
    if _ALL_DIGITS.fullmatch(kw):
        return re.search(rf"(?<![0-9]){re.escape(kw)}(?![0-9])", text) is not None
    return kw in text


def find_best_project(projects: Iterable, text: str) -> Optional[object]:
    """Return the project whose longest matching keyword is longest overall."""
    text = text.lower()
    best, best_len = None, 0
    for p in projects:
        for kw in p.keyword_list():
            if len(kw) > best_len and keyword_in_text(kw, text):
                best, best_len = p, len(kw)
    return best


def number_variants(project_number: str) -> list[str]:
    """Extra keywords derived from a project number.

    "P-2607" -> ["2607"] so a document titled "2607 Arboricultural Impact
    Assessment Report" matches.  Only digit runs of 4+ are used, to keep the
    bare number specific enough.
    """
    m = _PREFIXED_NUMBER.fullmatch((project_number or "").strip())
    return [m.group(1)] if m else []
