"""حالت ساده: فقط از متن سند، ۱ تا ۲ درخواست LLM، بدون وب. LLM کاملاً mock است."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from click.testing import CliRunner

from darsamooz.config import Settings
from darsamooz.llm import FallbackLLMProvider
from darsamooz.simple import (
    SimpleError,
    classify_llm_error,
    generate_simple,
    pick_chunks,
    primary_provider,
    run_simple,
    split_counts,
)

TEXT = (
    "اختلاف پتانسیل الکتریکی بین دو نقطه برابر با کار انجام‌شده بر واحد بار است. "
    "چگالی یک ماده برابر با جرم واحد حجم آن ماده است و یکای آن در SI کیلوگرم بر متر مکعب است. "
    "برای اندازه‌گیری چگالی یک جسم جامد جرم آن را با ترازو و حجم آن را با استوانه مدرج اندازه می‌گیریم. "
) * 3

Q_OK1 = {
    "stem": "یکای چگالی در SI کدام است؟",
    "options": ["کیلوگرم بر متر مکعب", "گرم بر ثانیه", "نیوتون", "ژول"],
    "correct_index": 0,
    "explanation": "چگالی جرم بر حجم است.",
    "difficulty": "easy",
    "source_quote": "یکای آن در SI کیلوگرم بر متر مکعب است",
}
# متن PDF «اختالف» دارد ولی متن اینجا «اختلاف» است؛ نرمال‌سازی باید هر دو را یکی بگیرد
Q_OK2 = {
    "stem": "اختلاف پتانسیل بین دو نقطه چه کمیتی را نشان می‌دهد؟",
    "options": ["کار بر واحد بار", "جرم", "حجم", "دما"],
    "correct_index": 0,
    "explanation": "تعریف اختلاف پتانسیل است.",
    "difficulty": "medium",
    "source_quote": "اختالف پتانسیل الکتریکی بین دو نقطه برابر با کار انجام‌شده بر واحد بار",
}
Q_DUP_OPTS = {**Q_OK1, "stem": "سؤال با گزینه تکراری چیست؟", "options": ["الف", "الف", "ب", "ج"]}
Q_BAD_INDEX = {**Q_OK1, "stem": "سؤال با اندیس بد چیست؟", "correct_index": 7}
Q_BAD_QUOTE = {**Q_OK1, "stem": "سؤال با نقل‌قول ساختگی چیست؟", "source_quote": "این جمله هیچ‌جای متن وجود ندارد اصلاً"}
Q_NO_QUOTE = {k: v for k, v in Q_OK1.items() if k != "source_quote"} | {"stem": "سؤال بدون نقل‌قول چیست؟"}


class MockLLM:
    provider_label = "openrouter"
    model_label = "mock-model"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = 0

    def complete_json(self, system, user):
        self.calls += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        textbooks_dir=tmp_path / "data" / "textbooks",
        uploads_dir=tmp_path / "data" / "uploads",
        extracted_dir=tmp_path / "data" / "extracted",
        exports_dir=tmp_path / "data" / "exports",
        manifests_dir=tmp_path / "data" / "manifests",
    )


def test_local_checks_keep_good_drop_bad():
    llm = MockLLM({"questions": [Q_OK1, Q_OK2, Q_DUP_OPTS, Q_BAD_INDEX, Q_BAD_QUOTE, Q_NO_QUOTE]})
    res = run_simple(TEXT, provider=llm, count=5, rng=random.Random(1))
    assert llm.calls == 1 and res.llm_calls == 1  # بدون هیچ درخواست دوباره
    assert len(res.questions) == 2
    assert len(res.dropped) == 4
    for q in res.questions:
        assert len(set(q.options)) == 4 and 0 <= q.correct_index < 4
        assert q.source_refs and "simple_mode" in q.tags
        assert q.options[q.correct_index] in {"کیلوگرم بر متر مکعب", "کار بر واحد بار"}
    assert [q.id for q in res.questions] == ["simple-q001", "simple-q002"]


def test_duplicate_stems_dropped_and_count_trimmed():
    llm = MockLLM({"questions": [Q_OK1, dict(Q_OK1), Q_OK2]})
    res = run_simple(TEXT, provider=llm, count=1, rng=random.Random(2))
    assert len(res.questions) == 1
    assert any(d["reason"] == "سؤال تکراری" for d in res.dropped)


def test_quota_429_message_and_no_retry():
    llm = MockLLM(RuntimeError("LLM request failed HTTP 429: free-models-per-day"), {"questions": [Q_OK1]})
    with pytest.raises(SimpleError) as ei:
        run_simple(TEXT, provider=llm, count=5)
    assert ei.value.code == "quota" and ei.value.status == 429
    assert "۵۰" in ei.value.message_fa and "OpenRouter" in ei.value.message_fa
    assert llm.calls == 1  # نه retry، نه سوییچ


def test_classify_errors():
    assert classify_llm_error(RuntimeError("LLM request failed HTTP 401: x")).code == "auth"
    assert classify_llm_error(RuntimeError("LLM request failed HTTP 402: x")).code == "credit"
    assert classify_llm_error(RuntimeError("LLM request failed HTTP 503: x")).code == "upstream"
    assert classify_llm_error(RuntimeError("LLM did not return valid JSON: abc")).code == "bad_json"
    assert classify_llm_error(TimeoutError("x")).code == "timeout"


def test_calls_scale_with_count_and_stop_on_error():
    long_text = (TEXT + "\n\n") * 40
    assert len(pick_chunks(long_text, 5)) == 1
    assert len(pick_chunks(long_text, 10)) == 2
    assert len(pick_chunks(long_text, 20)) == 2  # سقف ۲ درخواست
    assert split_counts(5, 2) == [3, 2]
    llm = MockLLM(RuntimeError("LLM request failed HTTP 429: x"), {"questions": [Q_OK1]})
    with pytest.raises(SimpleError):
        run_simple(long_text, provider=llm, count=10)
    assert llm.calls == 1


def test_partial_success_keeps_first_chunk_and_reports_error():
    long_text = (TEXT + "\n\n") * 40
    llm = MockLLM({"questions": [Q_OK1, Q_OK2]}, RuntimeError("LLM request failed HTTP 429: x"))
    res = run_simple(long_text, provider=llm, count=10, rng=random.Random(3))
    assert len(res.questions) == 2 and res.llm_calls == 2 and res.errors


def test_generate_simple_exports(tmp_path):
    s = _settings(tmp_path)
    res = generate_simple(
        s, text=TEXT, label="t1", title="جزوه", count=2, provider=MockLLM({"questions": [Q_OK1, Q_OK2]})
    )
    assert res.prefix and res.prefix.startswith("simple-t1-")
    for p in res.paths.values():
        assert Path(p).is_file()
    raw = Path(res.paths["json"]).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and "mock-model" in raw.decode("utf-8")


def test_primary_provider_never_falls_back(monkeypatch):
    prim, fb = MockLLM(), MockLLM()
    wrapped = FallbackLLMProvider(
        prim, fb, primary_name="openrouter", primary_model="a", fallback_name="gemini", fallback_model="b"
    )
    monkeypatch.setattr("darsamooz.llm.get_provider", lambda *a, **k: wrapped)
    assert primary_provider(_settings(Path("."))) is prim


def test_cli_simple_text_file(tmp_path, monkeypatch):
    from darsamooz import cli

    s = _settings(tmp_path)
    monkeypatch.setattr(cli, "get_settings", lambda: s)
    llm = MockLLM({"questions": [Q_OK1, Q_OK2]})
    monkeypatch.setattr("darsamooz.simple.primary_provider", lambda *a, **k: llm)
    f = tmp_path / "jozve.txt"
    f.write_text(TEXT, encoding="utf-8")
    out = CliRunner().invoke(cli.main, ["simple", "--text-file", str(f), "--count", "2"])
    assert out.exit_code == 0, out.output
    assert "درخواست LLM: 1" in out.output and "پذیرفته: 2" in out.output
    assert llm.calls == 1


def test_cli_simple_quota_error(tmp_path, monkeypatch):
    from darsamooz import cli

    s = _settings(tmp_path)
    monkeypatch.setattr(cli, "get_settings", lambda: s)
    llm = MockLLM(RuntimeError("LLM request failed HTTP 429: x"))
    monkeypatch.setattr("darsamooz.simple.primary_provider", lambda *a, **k: llm)
    f = tmp_path / "jozve.txt"
    f.write_text(TEXT, encoding="utf-8")
    out = CliRunner().invoke(cli.main, ["simple", "--text-file", str(f)])
    assert out.exit_code != 0 and "۵۰" in out.output


# ------------------------------------------------------------------ web

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from darsamooz.web.app import create_app  # noqa: E402


@pytest.fixture()
def web(tmp_path, monkeypatch):
    exports = tmp_path / "exports"
    exports.mkdir()
    from darsamooz import config

    original = config.get_settings

    def patched():
        s = original()
        s.exports_dir = exports
        s.uploads_dir = tmp_path / "uploads"
        return s

    monkeypatch.setattr("darsamooz.config.get_settings", patched)
    monkeypatch.setattr("darsamooz.web.jobs.get_settings", patched)
    monkeypatch.setattr("darsamooz.web.app.get_settings", patched)
    with TestClient(create_app()) as c:
        yield c


def test_default_page_is_simple_and_advanced_still_there(web):
    r = web.get("/")
    assert r.status_code == 200 and "ساخت تست" in r.text and "simple.js" in r.text
    r = web.get("/advanced")
    assert r.status_code == 200 and "generate-form" in r.text


def test_web_simple_text_and_downloads(web, monkeypatch):
    llm = MockLLM({"questions": [Q_OK1, Q_OK2]})
    monkeypatch.setattr("darsamooz.simple.primary_provider", lambda *a, **k: llm)
    r = web.post("/api/simple/generate", data={"text": TEXT, "count": "2", "difficulty": "mixed"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["summary"]["accepted"] == 2 and d["summary"]["llm_calls"] == 1 and llm.calls == 1
    assert d["questions"][0]["correct_letter"] in ("الف", "ب", "ج", "د")
    for url in d["downloads"].values():
        assert web.get(url).status_code == 200
    assert web.get("/api/simple/download/simple-x/exe").status_code == 400
    assert web.get("/api/simple/download/..%2Fx/json").status_code in (400, 404)


def test_web_simple_txt_upload(web, monkeypatch):
    llm = MockLLM({"questions": [Q_OK1]})
    monkeypatch.setattr("darsamooz.simple.primary_provider", lambda *a, **k: llm)
    r = web.post(
        "/api/simple/generate",
        data={"count": "1"},
        files={"file": ("jozve.txt", TEXT.encode("utf-8"), "text/plain")},
    )
    assert r.status_code == 200, r.text
    r = web.post("/api/simple/generate", files={"file": ("a.exe", b"x", "application/octet-stream")})
    assert r.status_code == 400


def test_web_simple_quota_is_clear_persian(web, monkeypatch):
    llm = MockLLM(RuntimeError("LLM request failed HTTP 429: x"))
    monkeypatch.setattr("darsamooz.simple.primary_provider", lambda *a, **k: llm)
    r = web.post("/api/simple/generate", data={"text": TEXT, "count": "5"})
    assert r.status_code == 429
    assert "۵۰" in r.json()["detail"] and "OpenRouter" in r.json()["detail"]
    assert llm.calls == 1


def test_web_simple_all_dropped_is_422(web, monkeypatch):
    llm = MockLLM({"questions": [Q_BAD_QUOTE]})
    monkeypatch.setattr("darsamooz.simple.primary_provider", lambda *a, **k: llm)
    r = web.post("/api/simple/generate", data={"text": TEXT, "count": "1"})
    assert r.status_code == 422 and "بررسی" in r.json()["detail"]


def test_web_simple_validation(web):
    assert web.post("/api/simple/generate", data={"text": TEXT, "count": "0"}).status_code == 400
    assert web.post("/api/simple/generate", data={"text": TEXT, "difficulty": "x"}).status_code == 400


EN_TEXT = (
    "Anna lives in a small town with her parents. She usually gets up at seven o'clock "
    "and has breakfast with her family. Then she walks to school. Her best friend is Maya. "
    "They often talk about music after class. On Saturdays Anna helps her mother at the market. "
) * 4

EN_OK1 = {
    "stem": "What time does Anna usually get up?",
    "options": ["At six o'clock", "At seven o'clock", "At eight o'clock", "At nine o'clock"],
    "correct_index": 1,
    "explanation": "The text says she usually gets up at seven o'clock.",
    "difficulty": "easy",
    "item_type": "reading",
    "source_quote": "She usually gets up at seven o'clock and has breakfast with her family.",
}
EN_OK2 = {
    "stem": "Anna _____ to school.",
    "options": ["drives", "flies", "walks", "runs"],
    "correct_index": 2,
    "explanation": "The text says she walks to school.",
    "difficulty": "easy",
    "item_type": "grammar_gap",
    "source_quote": "Then she walks to school. Her best friend is Maya.",
}


def test_english_local_checks_accept_english_and_keep_quote():
    from darsamooz.simple import build_system_prompt, run_simple

    system = build_system_prompt("en", "A2")
    assert "CEFR A2" in system and "EFL" in system and "grammar gap-fill" in system
    llm = MockLLM({"questions": [EN_OK1, EN_OK2, Q_OK1]})
    res = run_simple(EN_TEXT, provider=llm, count=5, language="en", level="A2", rng=random.Random(1))
    assert llm.calls == 1 and res.language == "en" and res.level == "A2"
    assert len(res.questions) == 2
    stems = {q.stem for q in res.questions}
    assert EN_OK1["stem"] in stems and EN_OK2["stem"] in stems
    assert any("efl:reading" in q.tags for q in res.questions)
    assert any("efl:grammar_gap" in q.tags for q in res.questions)
    # Persian-only item must be dropped by the English language check
    assert any("English" in d["reason"] or "Persian" in d["reason"] for d in res.dropped)


def test_english_bad_quote_still_dropped():
    bad = {**EN_OK1, "stem": "A question with a fake quote?", "source_quote": "This sentence is not in the passage at all"}
    llm = MockLLM({"questions": [bad]})
    res = run_simple(EN_TEXT, provider=llm, count=1, language="en", level="A2")
    assert res.questions == [] and res.dropped


def test_cli_simple_english_text_file(tmp_path, monkeypatch):
    from darsamooz import cli

    s = _settings(tmp_path)
    monkeypatch.setattr(cli, "get_settings", lambda: s)
    llm = MockLLM({"questions": [EN_OK1, EN_OK2]})
    monkeypatch.setattr("darsamooz.simple.primary_provider", lambda *a, **k: llm)
    f = tmp_path / "unit1.txt"
    f.write_text(EN_TEXT, encoding="utf-8")
    out = CliRunner().invoke(
        cli.main,
        ["simple", "--text-file", str(f), "--count", "2", "--language", "en", "--level", "A2"],
    )
    assert out.exit_code == 0, out.output
    assert "پذیرفته: 2" in out.output
    assert llm.calls == 1


def test_cli_add_book(tmp_path, monkeypatch):
    from darsamooz import cli
    from darsamooz.ingest import read_book_meta

    s = _settings(tmp_path)
    s.extracted_dir.mkdir(parents=True)
    s.textbooks_dir.mkdir(parents=True)
    monkeypatch.setattr(cli, "get_settings", lambda: s)
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    body = (
        "Contents\nUnit 1 Family\nUnit 2 Work\n"
        "\fUnit 1 Family\nAnna lives in a small town with her parents. " + ("She gets up early. " * 50)
        + "\fUnit 2 Work\nTom works in an office in the city. " + ("He starts work at nine. " * 50)
    )

    def fake_extract(path, out_txt=None):
        if out_txt:
            Path(out_txt).parent.mkdir(parents=True, exist_ok=True)
            Path(out_txt).write_text(body, encoding="utf-8")
        return body

    monkeypatch.setattr("darsamooz.ingest.extract_pdf_text", fake_extract)
    out = CliRunner().invoke(
        cli.main,
        ["add-book", "--pdf", str(pdf), "--slug", "evolve2", "--title", "Evolve 2", "--language", "en", "--level", "A2"],
    )
    assert out.exit_code == 0, out.output
    assert "Unit 1" in out.output and "Unit 2" in out.output
    meta = read_book_meta("evolve2", s)
    assert meta["language"] == "en" and meta["level"] == "A2" and len(meta["chapters"]) == 2


def test_web_simple_english(web, monkeypatch):
    llm = MockLLM({"questions": [EN_OK1, EN_OK2]})
    monkeypatch.setattr("darsamooz.simple.primary_provider", lambda *a, **k: llm)
    r = web.post(
        "/api/simple/generate",
        data={"text": EN_TEXT, "count": "2", "difficulty": "mixed", "language": "en", "level": "A2"},
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["summary"]["language"] == "en" and d["summary"]["level"] == "A2"
    assert d["questions"][0]["correct_letter"] in ("A", "B", "C", "D")
    assert llm.calls == 1
