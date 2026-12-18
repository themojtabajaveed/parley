"""Yes/no lexicon for Hinglish in Latin, Devanagari and Urdu script. Negation wins."""

from __future__ import annotations

import unicodedata

AFFIRM_RAW = [
    "yes", "yeah", "yep", "yup", "ok", "okay", "sure", "correct", "confirm", "confirmed",
    "right", "go ahead", "do it", "haan", "haa", "han", "ha", "haanji", "ji", "theek", "thik",
    "theek hai", "sahi", "kar do", "kardo", "karo", "bilkul", "done",
    "हाँ", "हां", "जी", "ठीक", "सही", "कर दो", "बिल्कुल",
    "ہاں", "جی", "ٹھیک", "صحیح", "کر دو", "بالکل",
]  # fmt: skip

NEGATE_RAW = [
    "no", "nope", "not", "don't", "dont", "wait", "stop", "cancel", "hold on",
    "nahi", "nahin", "nai", "mat", "ruko", "ruk", "galat",
    "नहीं", "मत", "रुको", "गलत",
    "نہیں", "مت", "رکو", "غلط",
]  # fmt: skip


def normalize(text: str) -> str:
    """NFKC, lowercase, punctuation/symbols to spaces; letters, marks and digits survive.

    Marks (M*) are kept so Devanagari matras and Urdu diacritics stay attached.
    """
    text = unicodedata.normalize("NFKC", text).lower()
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        out.append(ch if cat[0] in "LMN" else " ")
    return " ".join("".join(out).split())


def tokens(text: str) -> list[str]:
    return normalize(text).split()


def _phrases(raw: list[str]) -> list[tuple[str, ...]]:
    return sorted({tuple(tokens(p)) for p in raw if tokens(p)}, key=len, reverse=True)


AFFIRM = _phrases(AFFIRM_RAW)
NEGATE = _phrases(NEGATE_RAW)


def _contains(toks: list[str], phrases: list[tuple[str, ...]]) -> bool:
    for ph in phrases:
        n = len(ph)
        for i in range(len(toks) - n + 1):
            if tuple(toks[i : i + n]) == ph:
                return True
    return False


def has_affirm(text: str) -> bool:
    return _contains(tokens(text), AFFIRM)


def has_negate(text: str) -> bool:
    return _contains(tokens(text), NEGATE)


def classify(text: str) -> str:
    """'negate' if any negation token appears (negation wins), else 'affirm', else 'none'."""
    if has_negate(text):
        return "negate"
    if has_affirm(text):
        return "affirm"
    return "none"


def compile_phrases(raw: list[str]) -> list[tuple[str, ...]]:
    """Public form of the phrase list, for other lexicons (live/closing.py)."""
    return _phrases(raw)


def has_phrase(text: str, phrases: list[tuple[str, ...]]) -> bool:
    return _contains(tokens(text), phrases)
