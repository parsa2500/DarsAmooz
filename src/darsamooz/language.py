"""Language and CEFR-level helpers for simple-mode generation."""

from __future__ import annotations

import re

CEFR_LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")
VALID_LANGUAGES = ("auto", "en", "fa")

_LEVEL_CLEAN = re.compile(r"^CEFR-?", re.IGNORECASE)


def normalize_language(value: str | None) -> str:
    """Return auto|en|fa. Unknown values become auto."""
    v = (value or "auto").strip().lower()
    if v in ("eng", "english"):
        return "en"
    if v in ("fa", "per", "persian", "farsi", "dari", "فارسی"):
        return "fa"
    if v in VALID_LANGUAGES:
        return v
    return "auto"


def normalize_level(value: str | None) -> str | None:
    """Return a CEFR code (A1–C2) or None. Raises ValueError if set but invalid."""
    if value is None:
        return None
    v = str(value).strip()
    if not v:
        return None
    v = _LEVEL_CLEAN.sub("", v).strip().upper().replace(" ", "")
    if v in CEFR_LEVELS:
        return v
    raise ValueError(f"invalid CEFR level: {value}")


def detect_language(text: str) -> str:
    """Guess fa or en from letter counts. Persian textbooks with SI units still count as fa."""
    sample = text or ""
    if len(sample) > 12000:
        sample = sample[:12000]
    fa = sum(1 for c in sample if "\u0600" <= c <= "\u06FF")
    en = sum(1 for c in sample if ("A" <= c <= "Z") or ("a" <= c <= "z"))
    if fa >= 80 and fa >= en * 0.25:
        return "fa"
    if en >= 80 and en > fa:
        return "en"
    if fa > en:
        return "fa"
    if en > fa:
        return "en"
    return "fa"


def resolve_language(value: str | None, text: str = "") -> str:
    """Resolve auto|en|fa to en or fa, using text when auto."""
    lang = normalize_language(value)
    if lang == "auto":
        return detect_language(text)
    return lang


def has_persian(text: str) -> bool:
    return any("\u0600" <= c <= "\u06FF" for c in text or "")


def has_latin(text: str) -> bool:
    return any(("A" <= c <= "Z") or ("a" <= c <= "z") for c in text or "")


def option_letters(language: str) -> tuple[str, str, str, str]:
    if language == "en":
        return ("A", "B", "C", "D")
    return ("الف", "ب", "ج", "د")


def unit_label(number: int, language: str = "fa") -> str:
    if language == "en":
        return f"Unit {number}"
    return f"فصل {number}"
