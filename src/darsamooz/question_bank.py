"""بانک سؤال: ذخیرهٔ دائمی همهٔ سؤال‌های تولیدشده (حالت ساده و پیشرفته) در SQLite محلی.

محل: data/question_bank.db (gitignored). تکراری‌ها با «صورت سؤال نرمال‌شده + کتاب» حذف می‌شوند.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from darsamooz.config import Settings, get_settings
from darsamooz.models import Question

logger = logging.getLogger(__name__)

BANK_FILENAME = "question_bank.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_slug TEXT NOT NULL,
    book_title TEXT,
    chapter INTEGER,
    chapter_title TEXT,
    language TEXT,
    level TEXT,
    difficulty TEXT,
    model TEXT,
    created_at TEXT NOT NULL,
    run_id TEXT,
    source_quote TEXT,
    review_status TEXT,
    mode TEXT,
    stem TEXT NOT NULL,
    stem_norm TEXT NOT NULL,
    question_json TEXT NOT NULL,
    UNIQUE (book_slug, stem_norm)
);
CREATE INDEX IF NOT EXISTS idx_q_book ON questions (book_slug, chapter);
CREATE INDEX IF NOT EXISTS idx_q_created ON questions (created_at);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def bank_path(settings: Settings | None = None) -> Path:
    """مسیر بانک. QUESTION_BANK_PATH اگر تنظیم شده باشد اولویت دارد."""
    override = (os.environ.get("QUESTION_BANK_PATH") or "").strip()
    if override:
        return Path(override)
    settings = settings or get_settings()
    data = Path(settings.data_dir)
    exports = Path(settings.exports_dir)
    # بعضی تست‌ها فقط exports_dir را به پوشهٔ موقت می‌برند و data_dir را پیش‌فرض می‌گذارند؛
    # در آن حالت بانک کنار خروجی‌ها می‌رود تا دیتابیس واقعی پروژه دست نخورد.
    if not data.is_absolute() and exports.is_absolute():
        return exports.parent / BANK_FILENAME
    return data / BANK_FILENAME


@contextmanager
def _connect(settings: Settings | None = None, path: Path | None = None):
    p = Path(path) if path else bank_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(_SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def normalize_stem(stem: str) -> str:
    from darsamooz.validate import _quote_norm

    s = _quote_norm(stem or "")
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    return " ".join(s.lower().split())


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def book_info(book_slug: str, settings: Settings | None = None) -> dict[str, Any]:
    """عنوان، زبان و سطح کتاب از متادیتا."""
    from darsamooz.ingest import PHYSICS10_SLUG, read_book_meta

    title = None
    language = None
    level = None
    try:
        meta = read_book_meta(book_slug, settings) or {}
    except Exception:  # noqa: BLE001
        meta = {}
    title = meta.get("title")
    language = meta.get("language")
    level = meta.get("level")
    if book_slug == PHYSICS10_SLUG:
        title = title or "فیزیک (۱) — پایه دهم"
        language = language or "fa"
    return {"title": title, "language": language, "level": level}


def _row_from_question(
    q: Question | dict[str, Any],
    *,
    book_slug: str,
    book_title: str | None,
    chapter: int | None,
    language: str | None,
    level: str | None,
    model: str | None,
    run_id: str | None,
    mode: str,
    created_at: str | None,
) -> dict[str, Any] | None:
    d = q.model_dump(mode="json") if isinstance(q, Question) else dict(q)
    stem = str(d.get("stem") or "").strip()
    norm = normalize_stem(stem)
    if not stem or not norm:
        return None
    refs = d.get("source_refs") or []
    quote = " / ".join(str(r) for r in refs if str(r).strip())
    chap = chapter if chapter is not None else d.get("chapter")
    return {
        "book_slug": book_slug,
        "book_title": book_title,
        "chapter": int(chap) if chap is not None else None,
        "chapter_title": d.get("chapter_title") or None,
        "language": language,
        "level": level,
        "difficulty": d.get("difficulty"),
        "model": model,
        "created_at": created_at or _now_iso(),
        "run_id": run_id,
        "source_quote": quote or None,
        "review_status": d.get("review_status") or "pending",
        "mode": mode,
        "stem": stem,
        "stem_norm": norm,
        "question_json": json.dumps(d, ensure_ascii=False),
    }


def add_questions(
    questions: Iterable[Question | dict[str, Any]],
    *,
    book_slug: str,
    settings: Settings | None = None,
    book_title: str | None = None,
    chapter: int | None = None,
    language: str | None = None,
    level: str | None = None,
    model: str | None = None,
    run_id: str | None = None,
    mode: str = "simple",
    created_at: str | None = None,
    path: Path | None = None,
) -> dict[str, int]:
    """سؤال‌ها را اضافه می‌کند؛ تکراری (همان کتاب + صورت نرمال‌شده) نادیده گرفته می‌شود."""
    info = book_info(book_slug, settings)
    book_title = book_title or info["title"] or book_slug
    language = language or info["language"]
    level = level or info["level"]
    added = dup = 0
    with _connect(settings, path) as conn:
        for q in questions:
            row = _row_from_question(
                q,
                book_slug=book_slug,
                book_title=book_title,
                chapter=chapter,
                language=language,
                level=level,
                model=model,
                run_id=run_id,
                mode=mode,
                created_at=created_at,
            )
            if row is None:
                continue
            cur = conn.execute(
                """INSERT OR IGNORE INTO questions
                (book_slug, book_title, chapter, chapter_title, language, level, difficulty, model,
                 created_at, run_id, source_quote, review_status, mode, stem, stem_norm, question_json)
                VALUES (:book_slug, :book_title, :chapter, :chapter_title, :language, :level, :difficulty,
                        :model, :created_at, :run_id, :source_quote, :review_status, :mode, :stem,
                        :stem_norm, :question_json)""",
                row,
            )
            if cur.rowcount:
                added += 1
            else:
                dup += 1
    return {"added": added, "duplicates": dup}


def save_safely(*args: Any, **kwargs: Any) -> dict[str, int] | None:
    """ذخیره در بانک؛ خطای بانک نباید تولید موفق را خراب کند، ولی لاگ می‌شود."""
    try:
        return add_questions(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("question bank save failed: %s", exc)
        return None


def _where(
    book: str | None,
    chapter: int | None,
    date_from: str | None,
    date_to: str | None,
    language: str | None = None,
    run_id: str | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if run_id:
        clauses.append("run_id = ?")
        params.append(run_id)
    if book:
        clauses.append("book_slug = ?")
        params.append(book)
    if chapter is not None:
        clauses.append("chapter = ?")
        params.append(int(chapter))
    if date_from:
        clauses.append("substr(created_at, 1, 10) >= ?")
        params.append(date_from[:10])
    if date_to:
        clauses.append("substr(created_at, 1, 10) <= ?")
        params.append(date_to[:10])
    if language:
        clauses.append("language = ?")
        params.append(language)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _row_to_dict(r: sqlite3.Row) -> dict[str, Any]:
    q = json.loads(r["question_json"])
    return {
        "bank_id": r["id"],
        "book_slug": r["book_slug"],
        "book_title": r["book_title"],
        "chapter": r["chapter"],
        "chapter_title": r["chapter_title"],
        "language": r["language"],
        "level": r["level"],
        "difficulty": r["difficulty"],
        "model": r["model"],
        "created_at": r["created_at"],
        "run_id": r["run_id"],
        "source_quote": r["source_quote"],
        "review_status": r["review_status"],
        "mode": r["mode"],
        "question": q,
    }


def list_questions(
    settings: Settings | None = None,
    *,
    book: str | None = None,
    chapter: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    language: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    path: Path | None = None,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    where, params = _where(book, chapter, date_from, date_to, language, run_id)
    sql = f"SELECT * FROM questions{where} ORDER BY created_at DESC, id DESC"
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params = [*params, int(limit), int(offset)]
    with _connect(settings, path) as conn:
        return [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]


def count_questions(
    settings: Settings | None = None,
    *,
    book: str | None = None,
    chapter: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    language: str | None = None,
    path: Path | None = None,
    run_id: str | None = None,
) -> int:
    where, params = _where(book, chapter, date_from, date_to, language, run_id)
    with _connect(settings, path) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM questions{where}", params).fetchone()[0])


def facets(settings: Settings | None = None, path: Path | None = None) -> dict[str, Any]:
    with _connect(settings, path) as conn:
        books = [
            {"book_slug": r["book_slug"], "book_title": r["book_title"], "count": r["n"]}
            for r in conn.execute(
                "SELECT book_slug, MAX(book_title) AS book_title, COUNT(*) AS n FROM questions "
                "GROUP BY book_slug ORDER BY book_slug"
            )
        ]
        chapters = [
            {"book_slug": r["book_slug"], "chapter": r["chapter"], "count": r["n"]}
            for r in conn.execute(
                "SELECT book_slug, chapter, COUNT(*) AS n FROM questions GROUP BY book_slug, chapter "
                "ORDER BY book_slug, chapter"
            )
        ]
        total = int(conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0])
    return {"books": books, "chapters": chapters, "total": total}


def recent_stems(
    book_slug: str,
    chapter: int | None = None,
    *,
    limit: int = 40,
    settings: Settings | None = None,
    path: Path | None = None,
) -> list[str]:
    """جدیدترین صورت سؤال‌های ذخیره‌شده برای همین کتاب (و فصل) — برای «تکرار نکن» در پرامپت."""
    if limit <= 0 or not book_slug:
        return []
    sql = "SELECT stem FROM questions WHERE book_slug = ?"
    params: list[Any] = [book_slug]
    if chapter is not None:
        sql += " AND chapter = ?"
        params.append(int(chapter))
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(int(limit))
    with _connect(settings, path) as conn:
        return [r[0] for r in conn.execute(sql, params).fetchall()]


def existing_stem_norms(
    book_slug: str, *, settings: Settings | None = None, path: Path | None = None
) -> set[str]:
    """همهٔ صورت‌های نرمال‌شدهٔ این کتاب (برای رد سؤال تکراری قبل از نمایش)."""
    if not book_slug:
        return set()
    with _connect(settings, path) as conn:
        return {r[0] for r in conn.execute("SELECT stem_norm FROM questions WHERE book_slug = ?", (book_slug,))}


_PATTERN_TAG = re.compile(r'"exam_pattern:([A-Za-z0-9_.-]+)"')


def pattern_usage(
    book_slug: str,
    chapter: int | None = None,
    *,
    limit: int = 200,
    settings: Settings | None = None,
    path: Path | None = None,
) -> dict[str, int]:
    """چند بار هر الگوی آزمون در سؤال‌های اخیر این کتاب/فصل به کار رفته (برای چرخش الگوها)."""
    if not book_slug:
        return {}
    sql = "SELECT question_json FROM questions WHERE book_slug = ?"
    params: list[Any] = [book_slug]
    if chapter is not None:
        sql += " AND chapter = ?"
        params.append(int(chapter))
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(int(limit))
    counts: dict[str, int] = {}
    with _connect(settings, path) as conn:
        for (qj,) in conn.execute(sql, params):
            for pid in _PATTERN_TAG.findall(qj or ""):
                counts[pid] = counts.get(pid, 0) + 1
    return counts


def list_runs(
    settings: Settings | None = None,
    *,
    book: str | None = None,
    limit: int = 200,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    """اجراهای قبلی (هر تولید یک run_id دارد) — برای دیدن تست‌های قدیمی به تفکیک اجرا."""
    sql = (
        "SELECT run_id, book_slug, MAX(book_title) AS book_title, MIN(chapter) AS chapter, "
        "MAX(model) AS model, MIN(created_at) AS created_at, MAX(mode) AS mode, COUNT(*) AS n "
        "FROM questions WHERE run_id IS NOT NULL AND run_id != ''"
    )
    params: list[Any] = []
    if book:
        sql += " AND book_slug = ?"
        params.append(book)
    sql += " GROUP BY run_id, book_slug ORDER BY created_at DESC LIMIT ?"
    params.append(int(limit))
    with _connect(settings, path) as conn:
        return [
            {
                "run_id": r["run_id"],
                "book_slug": r["book_slug"],
                "book_title": r["book_title"],
                "chapter": r["chapter"],
                "model": r["model"],
                "created_at": r["created_at"],
                "mode": r["mode"],
                "count": r["n"],
            }
            for r in conn.execute(sql, params).fetchall()
        ]


def delete_question(bank_id: int, settings: Settings | None = None, path: Path | None = None) -> bool:
    with _connect(settings, path) as conn:
        cur = conn.execute("DELETE FROM questions WHERE id = ?", (int(bank_id),))
        return cur.rowcount > 0


def get_meta(key: str, settings: Settings | None = None, path: Path | None = None) -> str | None:
    with _connect(settings, path) as conn:
        r = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return r[0] if r else None


def set_meta(key: str, value: str, settings: Settings | None = None, path: Path | None = None) -> None:
    with _connect(settings, path) as conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def records_to_questions(records: list[dict[str, Any]]) -> list[Question]:
    out: list[Question] = []
    for rec in records:
        d = dict(rec["question"])
        try:
            out.append(Question.model_validate(d))
        except Exception:  # noqa: BLE001
            continue
    return out


def export_records(records: list[dict[str, Any]], fmt: str, dest: Path, *, title: str = "سؤال‌های ذخیره‌شده") -> Path:
    """خروجی json / csv / md از رکوردهای بانک."""
    from darsamooz.export import export_csv, export_markdown

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "json":
        payload = {
            "count": len(records),
            "exported_at": _now_iso(),
            "questions": [
                {
                    **{k: v for k, v in rec.items() if k not in ("question",)},
                    **rec["question"],
                    "bank_id": rec["bank_id"],
                }
                for rec in records
            ],
        }
        dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    elif fmt == "csv":
        export_csv(records_to_questions(records), dest)
    elif fmt == "md":
        qs = records_to_questions(records)
        if qs:
            export_markdown(qs, dest, title=title)
        else:
            dest.write_text("# (سؤالی نیست)\n", encoding="utf-8")
    else:
        raise ValueError(f"قالب نامعتبر: {fmt}")
    return dest


# ------------------------------------------------------------------ import


_SIMPLE_NAME = re.compile(r"^simple-(?P<label>.+)-(?P<d>\d{8})-(?P<t>\d{6})\.json$")


def _slug_from_label(label: str) -> tuple[str, int | None]:
    m = re.match(r"^(?P<base>.+?)-ch(?P<ch>\d+)$", label)
    base, ch = (m.group("base"), int(m.group("ch"))) if m else (label, None)
    if base == "phys10":
        base = "physics10-riazi-110209"
    return base, ch


def import_exports(
    settings: Settings | None = None,
    *,
    exports_dir: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """ورود یک‌بارهٔ خروجی‌های قبلی: simple-*.json و phys10-ch1.json. تکراری‌ها رد می‌شوند."""
    settings = settings or get_settings()
    exports = Path(exports_dir or settings.exports_dir)
    if not force and get_meta("imported_exports_at", settings):
        return {"skipped": True, "reason": "قبلاً وارد شده", "added": 0, "duplicates": 0, "files": []}
    files = sorted(exports.glob("simple-*.json")) if exports.is_dir() else []
    p1 = exports / "phys10-ch1.json"
    if p1.is_file():
        files.append(p1)
    added = dup = 0
    report: list[dict[str, Any]] = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            report.append({"file": f.name, "error": str(exc)[:120]})
            continue
        qs = data.get("questions") if isinstance(data, dict) else data
        if not isinstance(qs, list) or not qs or not all(isinstance(q, dict) and "stem" in q for q in qs):
            report.append({"file": f.name, "skipped": "قالب سازگار نیست"})
            continue
        m = _SIMPLE_NAME.match(f.name)
        language = level = model = None
        mode = "advanced"
        if m:
            slug, ch = _slug_from_label(m.group("label"))
            mode = "simple"
            language = data.get("language")
            level = data.get("level")
            prov, mdl = data.get("provider"), data.get("model")
            model = f"{prov}/{mdl}" if prov and mdl else mdl
            stamp = datetime.strptime(m.group("d") + m.group("t"), "%Y%m%d%H%M%S")
            run_id = f.stem
        else:
            slug, ch = "physics10-riazi-110209", None
            stamp = datetime.fromtimestamp(f.stat().st_mtime)
            run_id = f.stem
        created = stamp.astimezone().isoformat(timespec="seconds")
        chapters = {q.get("chapter") for q in qs}
        chapter = ch if ch is not None else (chapters.pop() if len(chapters) == 1 else None)
        res = add_questions(
            qs,
            book_slug=slug,
            settings=settings,
            chapter=chapter,
            language=language,
            level=level,
            model=model,
            run_id=run_id,
            mode=f"import:{mode}",
            created_at=created,
        )
        added += res["added"]
        dup += res["duplicates"]
        report.append({"file": f.name, "book_slug": slug, **res})
    set_meta("imported_exports_at", datetime.now(timezone.utc).isoformat(), settings)
    return {"skipped": False, "added": added, "duplicates": dup, "files": report}
