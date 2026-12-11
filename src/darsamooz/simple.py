"""حالت ساده: فقط از متن سند، با کمترین تعداد درخواست به LLM، تست چهارگزینه‌ای بساز.

جریان کار:
  متن سند -> تکه‌بندی -> انتخاب ۱ تا ۲ تکه -> هر تکه فقط یک درخواست LLM
  -> بررسی‌های محلی و ارزان (ساختار JSON، ۴ گزینهٔ متفاوت، اندیس درست، وجود نقل‌قول در متن)
  -> خروجی json / csv / md.

نه جست‌وجوی وب، نه بستهٔ الگو، نه تشخیص موضوع، نه verify / quality / balance.
هیچ درخواست تکراری (retry) و هیچ جایگزینی خودکار ارائه‌دهنده وجود ندارد.
"""

from __future__ import annotations

import logging
import math
import random
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from darsamooz.chunking import chunk_chapter
from darsamooz.config import Settings, get_settings
from darsamooz.export import export_csv, export_markdown
from darsamooz.ingest import PHYSICS10_SLUG, chapter_title_for, load_extracted_chapters, read_book_meta
from darsamooz.language import normalize_language, normalize_level, resolve_language
from darsamooz.llm import FallbackLLMProvider, LLMProvider
from darsamooz.models import Chapter, Question
from darsamooz.review import save_questions_payload
from darsamooz.validate import _quote_norm, normalize_fa, validate_question_dict

logger = logging.getLogger(__name__)

SIMPLE_CHUNK_CHARS = 6000
SIMPLE_MIN_CHUNK_CHARS = 700
SIMPLE_MAX_CALLS = 2
SIMPLE_PER_CALL = 5  # تقریباً چند سؤال برای هر درخواست
SIMPLE_MAX_COUNT = 20
SIMPLE_EXTRA = 3  # سؤال اضافه در همان درخواست، چون بعضی در بررسی محلی ردّ می‌شوند
VALID_DIFFICULTIES = ("mixed", "easy", "medium", "hard")
VALID_LANGUAGES = ("auto", "en", "fa")

SIMPLE_SYSTEM = """You write Persian multiple-choice questions (تست چهارگزینه‌ای) for Iranian school students.
Use ONLY the TEXT given by the user. Do not use outside knowledge.
Return ONLY one JSON object, no markdown:
{"questions":[{"stem":"...","options":["...","...","...","..."],"correct_index":0,"explanation":"...","difficulty":"easy|medium|hard","source_quote":"..."}]}
Rules:
- stem, options and explanation are in Persian. Exactly 4 options, all different, exactly one correct.
- correct_index is the 0-based index of the correct option. Spread the correct answer over different positions.
- source_quote: ONE contiguous passage of 8 to 25 words copied character-for-character from the TEXT that proves the answer. Do not fix spelling and do not paraphrase it.
- Ask about understanding, reasons, comparisons or (if the text has formulas/numbers) a short calculation. Do not just repeat a heading or a one-line definition.
- Do not ask about page layout, figure/table numbers, or the book itself. No options like «همه موارد» or «هیچ‌کدام».
- Avoid negative questions such as «کدام مورد در متن ذکر نشده است؟»; ask what the text states or implies.
- explanation: one or two short Persian sentences.
"""

_DIFFICULTY_FA = {"mixed": "ترکیبی از آسان و متوسط و سخت", "easy": "آسان", "medium": "متوسط", "hard": "سخت"}

_SHUFFLE_SKIP = re.compile(
    r"همه|هیچ|هر دو|گزینه|all of the above|none of the above|none of these|both a and b|all the above",
    re.IGNORECASE,
)

_EFL_TYPES = {"vocabulary", "grammar_gap", "reading", "functional"}


class SimpleError(Exception):
    """خطای قابل‌نمایش به کاربر (پیام فارسی)."""

    def __init__(self, code: str, message_fa: str, *, status: int = 502) -> None:
        super().__init__(message_fa)
        self.code = code
        self.message_fa = message_fa
        self.status = status


def classify_llm_error(exc: BaseException) -> SimpleError:
    """خطای خام LLM را به پیام فارسی روشن تبدیل می‌کند. کلید یا متن حساس چاپ نمی‌شود."""
    if isinstance(exc, SimpleError):
        return exc
    msg = str(exc)
    low = msg.lower()
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)) or "timed out" in low:
        return SimpleError("timeout", "پاسخ مدل دیر رسید (timeout). کمی بعد دوباره امتحان کنید.")
    if isinstance(exc, (httpx.TransportError, ConnectionError)):
        return SimpleError("network", "اتصال به سرویس مدل برقرار نشد. اینترنت را بررسی کنید.")
    m = re.search(r"HTTP\s+(\d{3})", msg)
    if m:
        code = int(m.group(1))
        if code == 429:
            return SimpleError(
                "quota",
                "سهمیهٔ مدل تمام شده است (خطای ۴۲۹). مدل رایگان OpenRouter روزی فقط ۵۰ درخواست دارد "
                "و ساعت ۰۳:۳۰ به وقت تهران ریست می‌شود. بعد از آن دوباره امتحان کنید یا اعتبار حساب OpenRouter را شارژ کنید. "
                "برنامه خودکار به ارائه‌دهندهٔ دیگری سوییچ نمی‌کند.",
                status=429,
            )
        if code in (401, 403):
            return SimpleError("auth", f"کلید API پذیرفته نشد (HTTP {code}). مقدار OPENROUTER_API_KEY را در .env بررسی کنید.")
        if code == 402:
            return SimpleError("credit", "اعتبار حساب مدل کافی نیست (HTTP 402).")
        if code >= 500:
            return SimpleError("upstream", f"سرویس مدل موقتاً خطا داد (HTTP {code}). کمی بعد دوباره امتحان کنید.")
        return SimpleError("http", f"درخواست به مدل ناموفق بود (HTTP {code}).")
    if "no api key" in low:
        return SimpleError("no_key", "کلید API برای مدل در .env تنظیم نشده است.", status=400)
    if "valid json" in low or "json root" in low or "empty content" in low:
        return SimpleError("bad_json", "مدل پاسخ معتبر (JSON) برنگرداند. دوباره امتحان کنید.")
    return SimpleError("llm", f"خطا در فراخوانی مدل: {msg[:200]}")


def primary_provider(settings: Settings | None = None, *, model: str | None = None) -> LLMProvider:
    """فقط ارائه‌دهندهٔ اصلی؛ حتی اگر LLM_FALLBACK_PROVIDER تنظیم باشد، حالت ساده هرگز سوییچ نمی‌کند."""
    from darsamooz.llm import get_provider

    try:
        prov = get_provider(settings or get_settings(), model_override=model)
    except (RuntimeError, ValueError) as exc:
        raise classify_llm_error(exc) from exc
    if isinstance(prov, FallbackLLMProvider):
        return prov.primary
    return prov


# ---------------------------------------------------------------- chunk pick


def pick_chunks(
    text: str,
    count: int,
    *,
    max_calls: int = SIMPLE_MAX_CALLS,
    chunk_chars: int = SIMPLE_CHUNK_CHARS,
    rng: random.Random | None = None,
) -> list[str]:
    """۱ تا max_calls تکه از متن، پخش‌شده در طول سند (تکه‌های خیلی کوتاه حذف می‌شوند)."""
    rng = rng or random.Random()
    chunks = chunk_chapter(Chapter(number=1, title="", text=text), max_chars=chunk_chars, overlap=0)
    good = [c for c in chunks if len(c.strip()) >= SIMPLE_MIN_CHUNK_CHARS] or [c for c in chunks if c.strip()]
    if not good:
        return []
    k = max(1, min(max_calls, math.ceil(count / SIMPLE_PER_CALL), len(good)))
    if k >= len(good):
        return good[:k]
    picked: list[str] = []
    for i in range(k):  # یک تکه از هر بازهٔ مساوی
        lo = i * len(good) // k
        hi = max(lo + 1, (i + 1) * len(good) // k)
        picked.append(good[rng.randrange(lo, hi)])
    return picked


def split_counts(count: int, k: int) -> list[int]:
    base, extra = divmod(count, k)
    return [base + (1 if i < extra else 0) for i in range(k)]


def build_system_prompt(language: str, level: str | None) -> str:
    if language != "en":
        return SIMPLE_SYSTEM
    level_bit = f"CEFR {level}" if level else "the same level as the TEXT"
    return f"""You write English multiple-choice questions (4 options) for EFL / ESL learners.
The source is a {level_bit} English textbook unit. Use ONLY the TEXT given by the user. Do not use outside knowledge.
Vocabulary and grammar in the stem, options and explanation MUST stay within {level_bit}. Do not test words, grammar or topics that are not in this unit.
Return ONLY one JSON object, no markdown:
{{"questions":[{{"stem":"...","options":["...","...","...","..."],"correct_index":0,"explanation":"...","difficulty":"easy|medium|hard","item_type":"vocabulary|grammar_gap|reading|functional","source_quote":"..."}}]}}
Rules:
- stem, options and explanation are in English. Exactly 4 options, all different, exactly one correct.
- correct_index is the 0-based index of the correct option. Spread the correct answer over different positions.
- Use typical EFL item types, mixing when the TEXT allows it:
  * vocabulary in context
  * grammar gap-fill (complete the sentence; the blank can be in the stem)
  * reading comprehension based on the TEXT
  * functional language / dialogue completion
- source_quote: ONE contiguous passage of 8 to 25 words copied character-for-character from the TEXT that proves the answer. Do not fix spelling and do not paraphrase it. For a gap-fill item, quote the complete sentence from the TEXT that the item is based on.
- Do not ask about page layout, figure/table numbers, audio-script labels, or the book itself. No options like "all of the above" or "none of the above".
- Avoid negative questions such as "which is NOT mentioned"; ask what the text states or implies.
- explanation: one or two short English sentences at {level_bit}.
"""


def build_user_prompt(
    chunk: str,
    n: int,
    difficulty: str,
    language: str = "fa",
    level: str | None = None,
) -> str:
    if language == "en":
        level_line = f"CEFR level: {level}\n" if level else "Stay within the language level of the TEXT.\n"
        return (
            f"Number of questions: {n}\n"
            f"Difficulty (within the unit level): {difficulty}\n"
            f"{level_line}\n"
            f"TEXT:\n<<<\n{chunk.strip()}\n>>>"
        )
    return (
        f"تعداد سؤال: {n}\n"
        f"دشواری: {_DIFFICULTY_FA.get(difficulty, difficulty)}\n\n"
        f"TEXT:\n<<<\n{chunk.strip()}\n>>>"
    )


def resolve_simple_options(
    text: str,
    *,
    language: str | None = "auto",
    level: str | None = None,
    book_slug: str | None = None,
    settings: Settings | None = None,
) -> tuple[str, str | None]:
    """Resolve language (en|fa) and optional CEFR level from args, book meta, and text."""
    meta = read_book_meta(book_slug, settings) if book_slug else None
    lang_in = normalize_language(language)
    if lang_in == "auto" and meta and meta.get("language") in ("en", "fa"):
        lang = meta["language"]
    else:
        lang = resolve_language(lang_in, text)
    raw_level = level if level else (meta.get("level") if meta else None)
    if lang != "en":
        return lang, None
    try:
        return lang, normalize_level(raw_level)
    except ValueError as exc:
        raise SimpleError("bad_input", f"سطح نامعتبر است: {raw_level}", status=400) from exc


# -------------------------------------------------------------------- result


@dataclass
class SimpleResult:
    questions: list[Question] = field(default_factory=list)
    dropped: list[dict[str, str]] = field(default_factory=list)
    requested: int = 0
    llm_calls: int = 0
    chunks_used: int = 0
    errors: list[str] = field(default_factory=list)
    provider: str | None = None
    model: str | None = None
    prefix: str | None = None
    paths: dict[str, str] = field(default_factory=dict)
    language: str = "fa"
    level: str | None = None
    bank: dict[str, int] | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "mode": "simple",
            "requested": self.requested,
            "accepted": len(self.questions),
            "dropped": len(self.dropped),
            "llm_calls": self.llm_calls,
            "chunks_used": self.chunks_used,
            "errors": self.errors,
            "provider": self.provider,
            "model": self.model,
            "language": self.language,
            "level": self.level,
        }


def _items_from(payload: dict[str, Any]) -> list[Any]:
    items = payload.get("questions")
    if items is None:
        for v in payload.values():
            if isinstance(v, list):
                items = v
                break
    return items if isinstance(items, list) else []


def _local_check(
    raw: Any,
    *,
    chunk: str,
    chapter: int,
    chapter_title: str,
    qid: str,
    difficulty: str,
    language: str,
) -> Question:
    """بررسی‌های محلی؛ در صورت مشکل ValueError می‌دهد."""
    if not isinstance(raw, dict):
        raise ValueError("آیتم سؤال یک شیء JSON نیست")
    quote = str(raw.get("source_quote") or raw.get("quote") or "").strip()
    if not quote:
        raise ValueError("نقل‌قول منبع ندارد")
    d = dict(raw)
    d["source_refs"] = [quote]
    d.pop("pattern", None)
    if difficulty != "mixed":
        d["difficulty"] = difficulty
    corr = d.get("correct_index", d.get("answer_index"))
    if isinstance(corr, bool) or not isinstance(corr, (int, str)):
        raise ValueError("correct_index نامعتبر")
    try:
        d["correct_index"] = int(corr)
    except (TypeError, ValueError) as exc:
        raise ValueError("correct_index نامعتبر") from exc
    if not 0 <= d["correct_index"] <= 3:
        raise ValueError("correct_index خارج از ۰ تا ۳")
    opts = d.get("options")
    if not isinstance(opts, list) or len(opts) != 4:
        raise ValueError("باید دقیقاً ۴ گزینه باشد")
    if len({normalize_fa(str(o)) for o in opts}) < 4:
        raise ValueError("گزینه‌ها یکتا نیستند")
    q = validate_question_dict(
        d,
        chapter=chapter,
        chapter_title=chapter_title,
        qid=qid,
        unit_text=chunk,
        require_grounding=True,
        language=language,
    )
    q.tags = [*q.tags, "simple_mode"]
    item_type = str(raw.get("item_type") or "").strip().lower().replace(" ", "_")
    if item_type in _EFL_TYPES and f"efl:{item_type}" not in q.tags:
        q.tags = [*q.tags, f"efl:{item_type}"]
    return q


def _maybe_shuffle(q: Question, rng: random.Random) -> Question:
    """جابه‌جایی محلی گزینه‌ها (بدون LLM) تا جواب درست همیشه در یک جایگاه نباشد."""
    joined = " ".join(q.options + [q.explanation])
    if _SHUFFLE_SKIP.search(joined):
        return q
    order = list(range(4))
    rng.shuffle(order)
    q.options = [q.options[i] for i in order]
    q.correct_index = order.index(q.correct_index)
    return q


def run_simple(
    text: str,
    *,
    provider: LLMProvider,
    count: int = 5,
    difficulty: str = "mixed",
    chapter: int = 1,
    chapter_title: str = "",
    id_prefix: str = "simple",
    max_calls: int = SIMPLE_MAX_CALLS,
    rng: random.Random | None = None,
    language: str = "auto",
    level: str | None = None,
    book_slug: str | None = None,
    settings: Settings | None = None,
) -> SimpleResult:
    """تولید ساده؛ هر تکه فقط یک درخواست. خطای مدل → ادامه نمی‌دهیم و دوباره تلاش نمی‌کنیم."""
    if difficulty not in VALID_DIFFICULTIES:
        raise SimpleError("bad_input", "دشواری نامعتبر است.", status=400)
    if normalize_language(language) not in VALID_LANGUAGES:
        raise SimpleError("bad_input", "زبان نامعتبر است.", status=400)
    count = max(1, min(int(count), SIMPLE_MAX_COUNT))
    if not (text or "").strip():
        raise SimpleError("empty", "متنی برای ساخت سؤال پیدا نشد.", status=400)
    lang, lvl = resolve_simple_options(
        text, language=language, level=level, book_slug=book_slug, settings=settings
    )
    rng = rng or random.Random()
    chunks = pick_chunks(text, count, max_calls=max_calls, rng=rng)
    if not chunks:
        raise SimpleError("empty", "متن سند خالی یا بیش از حد کوتاه است.", status=400)

    res = SimpleResult(requested=count, chunks_used=len(chunks), language=lang, level=lvl)
    res.provider = getattr(provider, "provider_label", None)
    res.model = getattr(provider, "model_label", None)
    seen: set[str] = set()
    first_error: SimpleError | None = None
    system = build_system_prompt(lang, lvl)

    for chunk, n in zip(chunks, split_counts(count, len(chunks))):
        if n <= 0:
            continue
        ask = min(n + SIMPLE_EXTRA, SIMPLE_MAX_COUNT + SIMPLE_EXTRA)  # چند سؤال اضافه به‌جای درخواست دوباره
        res.llm_calls += 1
        try:
            payload = provider.complete_json(system, build_user_prompt(chunk, ask, difficulty, lang, lvl))
        except Exception as exc:  # noqa: BLE001
            err = classify_llm_error(exc)
            logger.warning("simple mode LLM call failed: %s", err.code)
            res.errors.append(err.message_fa)
            first_error = first_error or err
            break  # بدون retry و بدون درخواست بعدی
        for raw in _items_from(payload):
            qid = f"{id_prefix}-q{len(res.questions) + 1:03d}"
            try:
                q = _local_check(
                    raw,
                    chunk=chunk,
                    chapter=chapter,
                    chapter_title=chapter_title,
                    qid=qid,
                    difficulty=difficulty,
                    language=lang,
                )
            except Exception as exc:  # noqa: BLE001
                stem = str(raw.get("stem") or "")[:80] if isinstance(raw, dict) else ""
                res.dropped.append({"reason": str(exc)[:160], "stem": stem})
                continue
            key = _quote_norm(q.stem)
            if key in seen:
                res.dropped.append({"reason": "سؤال تکراری", "stem": q.stem[:80]})
                continue
            seen.add(key)
            res.questions.append(_maybe_shuffle(q, rng))

    if not res.questions and first_error is not None:
        raise first_error
    if len(res.questions) > count:
        for extra in res.questions[count:]:
            res.dropped.append({"reason": "اضافه بر تعداد درخواستی", "stem": extra.stem[:80]})
        res.questions = res.questions[:count]
    for i, q in enumerate(res.questions, start=1):
        q.id = f"{id_prefix}-q{i:03d}"
    return res


# ------------------------------------------------------------------- sources


def load_source_text(
    settings: Settings, book_slug: str, chapter: int | None
) -> tuple[str, int, str]:
    """(متن، شمارهٔ فصل، عنوان). chapter=None یا 0 یعنی کل منبع."""
    chapters = load_extracted_chapters(book_slug, settings)
    if not chapters:
        raise SimpleError("no_source", "برای این منبع متنی استخراج نشده است. اول PDF را بخوانید.", status=404)
    if chapter:
        for c in chapters:
            if c.number == chapter:
                return c.text, c.number, chapter_title_for(book_slug, c.number, settings)
        raise SimpleError("no_chapter", f"فصل {chapter} برای این منبع نیست.", status=404)
    title = chapter_title_for(book_slug, chapters[0].number, settings) if len(chapters) == 1 else "کل سند"
    return "\n\n".join(c.text for c in chapters), chapters[0].number if len(chapters) == 1 else 1, title


# -------------------------------------------------------------------- export


def export_result(res: SimpleResult, settings: Settings, *, label: str, title: str) -> SimpleResult:
    """ذخیرهٔ json (با متادیتا)، csv و md در پوشهٔ exports."""
    exports = Path(settings.exports_dir)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^a-zA-Z0-9_.-]+", "-", label).strip("-_.")[:60] or "doc"
    prefix = f"simple-{safe}-{stamp}"
    exports.mkdir(parents=True, exist_ok=True)
    jp = exports / f"{prefix}.json"
    save_questions_payload(jp, res.questions, meta=res.summary())
    export_csv(res.questions, jp.with_suffix(".csv"))
    export_markdown(res.questions, jp.with_suffix(".md"), title=f"تست‌های {title}", book_title=title)
    res.prefix = prefix
    res.paths = {"json": str(jp), "csv": str(jp.with_suffix(".csv")), "md": str(jp.with_suffix(".md"))}
    return res


def save_to_bank(
    res: SimpleResult,
    settings: Settings,
    *,
    book_slug: str,
    book_title: str | None,
    chapter: int,
) -> dict[str, int] | None:
    """ذخیرهٔ خودکار سؤال‌های پذیرفته‌شده در بانک سؤال (data/question_bank.db)."""
    from darsamooz.question_bank import save_safely

    model = f"{res.provider}/{res.model}" if res.provider and res.model else res.model
    bank = save_safely(
        res.questions,
        book_slug=book_slug,
        settings=settings,
        book_title=book_title,
        chapter=chapter,
        language=res.language,
        level=res.level,
        model=model,
        run_id=res.prefix,
        mode="simple",
    )
    res.bank = bank
    return bank


def generate_simple(
    settings: Settings,
    *,
    text: str,
    label: str,
    title: str,
    chapter: int = 1,
    count: int = 5,
    difficulty: str = "mixed",
    provider: LLMProvider | None = None,
    model: str | None = None,
    rng: random.Random | None = None,
    language: str = "auto",
    level: str | None = None,
    book_slug: str | None = None,
) -> SimpleResult:
    """کل مسیر ساده: متن -> LLM -> بررسی محلی -> خروجی."""
    prov = provider or primary_provider(settings, model=model)
    res = run_simple(
        text,
        provider=prov,
        count=count,
        difficulty=difficulty,
        chapter=chapter,
        chapter_title=title,
        id_prefix=re.sub(r"[^a-zA-Z0-9]+", "", label)[:12] or "simple",
        rng=rng,
        language=language,
        level=level,
        book_slug=book_slug,
        settings=settings,
    )
    if res.questions:
        export_result(res, settings, label=label, title=title)
        save_to_bank(
            res,
            settings,
            book_slug=book_slug or label,
            book_title=None if book_slug else title,
            chapter=chapter,
        )
    return res


def default_label(book_slug: str, chapter: int | None) -> str:
    base = "phys10" if book_slug == PHYSICS10_SLUG else book_slug
    return f"{base}-ch{chapter}" if chapter else base
