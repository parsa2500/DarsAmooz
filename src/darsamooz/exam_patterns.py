"""پایگاه دانش الگوهای آزمون (ایستا، داخل مخزن): data/patterns/*.json

این داده‌ها یک‌بار با پژوهش وب جمع‌آوری و با منبع (URL) ذخیره شده‌اند؛ در زمان اجرا هیچ جست‌وجوی وبی
انجام نمی‌شود (ایجنت‌های یابنده خاموش می‌مانند). برای هر سؤال یک الگو انتخاب و دستورش در پرامپت گذاشته می‌شود.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

REQUIRED_PATTERN_KEYS = ("id", "name_fa", "question_type", "instruction")
_DIGITS = re.compile(r"[0-9۰-۹٠-٩]")
_PHYSICS_HINTS = (
    "فیزیک", "نیرو", "انرژی", "چگالی", "یکا", "اندازه‌گیری", "اندازه گیری", "سرعت", "شتاب", "فشار",
    "دما", "گرما", "جرم", "کار ", "توان", "ولتاژ", "جریان الکتریکی", "متر", "کیلوگرم", "SI",
)


class PatternFileError(ValueError):
    """فایل الگو ساختار درست ندارد."""


def patterns_dir() -> Path:
    override = (os.environ.get("DARSAMOOZ_PATTERNS_DIR") or "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "data" / "patterns"


def validate_pattern_file(data: Any, name: str = "?") -> dict[str, Any]:
    if not isinstance(data, dict):
        raise PatternFileError(f"{name}: root must be an object")
    for key in ("id", "exam_styles", "languages", "patterns", "sources"):
        if key not in data:
            raise PatternFileError(f"{name}: missing {key!r}")
    if not isinstance(data["patterns"], list) or not data["patterns"]:
        raise PatternFileError(f"{name}: patterns must be a non-empty list")
    source_ids = {s.get("id") for s in data["sources"] if isinstance(s, dict)}
    for s in data["sources"]:
        if not isinstance(s, dict) or not str(s.get("url", "")).startswith("http"):
            raise PatternFileError(f"{name}: every source needs an http(s) url")
    seen: set[str] = set()
    for p in data["patterns"]:
        if not isinstance(p, dict):
            raise PatternFileError(f"{name}: pattern must be an object")
        for key in REQUIRED_PATTERN_KEYS:
            if not str(p.get(key) or "").strip():
                raise PatternFileError(f"{name}: pattern missing {key!r}")
        if p["id"] in seen:
            raise PatternFileError(f"{name}: duplicate pattern id {p['id']!r}")
        seen.add(p["id"])
        for sid in p.get("sources") or []:
            if sid not in source_ids:
                raise PatternFileError(f"{name}: pattern {p['id']!r} cites unknown source {sid!r}")
    return data


def load_pattern_files(directory: Path | None = None) -> list[dict[str, Any]]:
    """همهٔ فایل‌های الگو؛ فایل خراب با هشدار رد می‌شود (برنامه نمی‌خوابد)."""
    d = Path(directory) if directory else patterns_dir()
    out: list[dict[str, Any]] = []
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8-sig"))
            out.append(validate_pattern_file(data, f.name))
        except (OSError, json.JSONDecodeError, PatternFileError) as exc:
            logger.warning("pattern file skipped: %s (%s)", f.name, exc)
    return out


def resolve_style(style: str | None, language: str) -> str:
    """auto ← فارسی: کنکور، انگلیسی: cefr. برای متن انگلیسی همیشه الگوهای زبان (cefr) به کار می‌رود."""
    s = (style or "auto").strip().lower()
    if language == "en":
        return "cefr"
    if s in ("auto", "cefr", ""):
        return "konkur"
    return s


def detect_subject(text: str, language: str, book_slug: str | None = None) -> str:
    if language == "en":
        return "english"
    slug = (book_slug or "").lower()
    if "physic" in slug or "fizik" in slug:
        return "physics"
    sample = (text or "")[:20000]
    hits = sum(1 for h in _PHYSICS_HINTS if h in sample)
    return "physics" if hits >= 4 else "general"


def text_has_numbers(text: str, minimum: int = 3) -> bool:
    return len(_DIGITS.findall(text or "")) >= minimum


def collect(
    style: str,
    language: str,
    subject: str,
    files: list[dict[str, Any]] | None = None,
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """(قواعد سبک، الگوها، منابع) برای یک سبک/زبان/درس."""
    files = load_pattern_files() if files is None else files
    rules: list[str] = []
    patterns: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    for f in files:
        langs = f.get("languages") or []
        if language not in langs:
            continue
        subjects = f.get("subjects") or ["*"]
        subject_ok = "*" in subjects or subject in subjects
        styles = f.get("exam_styles") or []
        if f.get("base_rules_for_all"):
            rules.extend(f.get("style_rules") or [])
        if style not in styles or not subject_ok:
            continue
        if not f.get("base_rules_for_all"):
            rules.extend(f.get("style_rules") or [])
        # فایل پایه (general_mcq) فقط در سبک general الگو می‌دهد؛ در بقیه فقط قواعدش
        if f.get("base_rules_for_all") and style != "general":
            continue
        for p in f["patterns"]:
            patterns.append({**p, "file": f["id"]})
        sources.extend(f.get("sources") or [])
    return rules, patterns, sources


def select_plan(
    patterns: list[dict[str, Any]],
    n: int,
    *,
    question_types: list[str] | None = None,
    has_numbers: bool = True,
    usage: dict[str, int] | None = None,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """برای n سؤال، n الگو: کم‌استفاده‌ترها اول (چرخش الگوها)، بدون تکرار تا وقتی الگو کم نیاید."""
    rng = rng or random.Random()
    usage = usage or {}
    pool = list(patterns)
    if question_types:
        allowed = set(question_types)
        filtered = [p for p in pool if p.get("question_type") in allowed]
        pool = filtered or pool
    if not has_numbers:
        pool = [p for p in pool if not p.get("needs_numbers")] or pool
    if not pool or n <= 0:
        return []
    keyed = [(usage.get(p["id"], 0), rng.random(), p) for p in pool]
    keyed.sort(key=lambda t: (t[0], t[1]))
    ordered = [p for _, _, p in keyed]
    plan: list[dict[str, Any]] = []
    negatives = 0
    i = 0
    guard = 0
    while len(plan) < n and guard < n * 10 + len(ordered):
        p = ordered[i % len(ordered)]
        i += 1
        guard += 1
        if p.get("allows_negative"):
            if negatives >= 1:
                continue
            negatives += 1
        plan.append(p)
    rng.shuffle(plan)
    return plan


def plan_prompt_block(plan: list[dict[str, Any]], language: str) -> str:
    if not plan:
        return ""
    lines = [
        "QUESTION PLAN — write the questions in this order, one per line of the plan. "
        "Set \"pattern_id\" and \"question_type\" of each question to the values given here. "
        "If the TEXT cannot support a planned pattern, write a good question of the same question_type instead "
        "and still set its pattern_id.",
    ]
    for k, p in enumerate(plan, start=1):
        tips = "; ".join(p.get("distractor_tips") or [])
        lines.append(
            f"{k}. pattern_id={p['id']} | question_type={p.get('question_type')} | "
            f"level={p.get('cognitive_level', '-')} | {p['instruction']}"
            + (f" Distractors: {tips}" if tips else "")
        )
    return "\n".join(lines)


def history_prompt_block(stems: list[str], language: str, *, max_chars: int = 140) -> str:
    """سؤال‌های قبلی همین کتاب/فصل برای جلوگیری از تکرار."""
    if not stems:
        return ""
    head = (
        "ALREADY ASKED — these questions exist in the question bank for this source. "
        "Do NOT repeat them or write paraphrases of them; choose different facts, angles and question types:"
    )
    body = [f"- {s.strip()[:max_chars]}" for s in stems if s and s.strip()]
    return head + "\n" + "\n".join(body)


def summary(files: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """برای صفحه تنظیمات / CLI: چند فایل، چند الگو، چند منبع."""
    files = load_pattern_files() if files is None else files
    return {
        "files": [
            {
                "id": f["id"],
                "title_fa": f.get("title_fa"),
                "exam_styles": f.get("exam_styles"),
                "languages": f.get("languages"),
                "subjects": f.get("subjects"),
                "patterns": len(f["patterns"]),
                "sources": len(f.get("sources") or []),
            }
            for f in files
        ],
        "total_patterns": sum(len(f["patterns"]) for f in files),
        "total_sources": len({s.get("url") for f in files for s in f.get("sources") or []}),
        "directory": str(patterns_dir()),
    }
