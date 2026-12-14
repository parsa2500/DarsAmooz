"""ایجنت‌های یابنده خاموش (پیش‌فرض) + بانک سؤال. LLM کاملاً mock است."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from darsamooz.config import Settings
from darsamooz.simple import generate_simple

pytestmark = pytest.mark.finder_disabled

TEXT = (
    "اختلاف پتانسیل الکتریکی بین دو نقطه برابر با کار انجام‌شده بر واحد بار است. "
    "چگالی یک ماده برابر با جرم واحد حجم آن ماده است و یکای آن در SI کیلوگرم بر متر مکعب است. "
) * 4

Q1 = {
    "stem": "یکای چگالی در SI کدام است؟",
    "options": ["کیلوگرم بر متر مکعب", "گرم بر ثانیه", "نیوتون", "ژول"],
    "correct_index": 0,
    "explanation": "چگالی جرم بر حجم است.",
    "difficulty": "easy",
    "source_quote": "یکای آن در SI کیلوگرم بر متر مکعب است",
}
Q2 = {
    "stem": "اختلاف پتانسیل بین دو نقطه چه کمیتی را نشان می‌دهد؟",
    "options": ["کار بر واحد بار", "جرم", "حجم", "دما"],
    "correct_index": 0,
    "explanation": "تعریف اختلاف پتانسیل است.",
    "difficulty": "medium",
    "source_quote": "اختلاف پتانسیل الکتریکی بین دو نقطه برابر با کار انجام‌شده بر واحد بار",
}


class MockLLM:
    provider_label = "openrouter"
    model_label = "mock-model"

    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def complete_json(self, system, user):
        self.calls += 1
        return self.payload


def _settings(tmp_path: Path) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data",
        textbooks_dir=tmp_path / "data" / "textbooks",
        uploads_dir=tmp_path / "data" / "uploads",
        extracted_dir=tmp_path / "data" / "extracted",
        exports_dir=tmp_path / "data" / "exports",
        manifests_dir=tmp_path / "data" / "manifests",
    )
    s.exports_dir.mkdir(parents=True, exist_ok=True)
    return s


def _q(stem: str, **kw) -> dict:
    return {
        "id": "x",
        "chapter": 1,
        "stem": stem,
        "options": ["a", "b", "c", "d"],
        "correct_index": 0,
        "explanation": "why",
        "source_refs": ["quote"],
        **kw,
    }


# ------------------------------------------------------------------ finder flag


def test_flag_default_off_and_env_on(monkeypatch):
    from darsamooz.finder import finder_agents_enabled

    monkeypatch.delenv("FINDER_AGENTS_ENABLED", raising=False)
    assert finder_agents_enabled() is False
    monkeypatch.setenv("FINDER_AGENTS_ENABLED", "true")
    assert finder_agents_enabled() is True


def test_flag_blocks_network_and_finder_steps(monkeypatch):
    import httpx

    from darsamooz import patterns, style_mine, topic, web_search
    from darsamooz.finder import FinderDisabledError

    def boom(*a, **k):
        raise AssertionError("network call attempted")

    monkeypatch.setattr(httpx, "Client", boom)
    monkeypatch.setattr(httpx, "get", boom, raising=False)
    monkeypatch.setattr(httpx, "post", boom, raising=False)
    for fn, args in [
        (web_search.search_tavily, ("q",)),
        (web_search.search_google_cse, ("q",)),
        (web_search.search_duckduckgo, ("q",)),
        (web_search.web_research, (["q"],)),
    ]:
        with pytest.raises(FinderDisabledError):
            if fn is web_search.web_research:
                fn(*args, topic_line="t")
            else:
                fn(*args)
    with pytest.raises(FinderDisabledError):
        topic.analyze_topic("s", 1, provider=MockLLM({}))
    with pytest.raises(FinderDisabledError):
        patterns.mine_web_patterns("s", 1, provider=MockLLM({}))
    with pytest.raises(FinderDisabledError):
        style_mine.mine_style_pack("t", book_slug="s", chapter=1, provider=MockLLM({}))


def test_cli_search_commands_are_noop(monkeypatch):
    from darsamooz import cli

    def boom(*a, **k):
        raise AssertionError("provider must not be built")

    monkeypatch.setattr(cli, "_cli_provider", boom)
    runner = CliRunner()
    for cmd in (["analyze-topic", "--chapter", "1"], ["mine-web-patterns", "--chapter", "1"]):
        out = runner.invoke(cli.main, cmd)
        assert out.exit_code == 0, out.output
        assert "خاموش" in out.output and "FINDER_AGENTS_ENABLED" in out.output


def test_generate_ignores_pattern_pack_when_disabled(monkeypatch, tmp_path):
    from darsamooz import generate

    seen = {}

    def fake_resolve(pattern_pack, *a, **k):
        seen["pattern_pack"] = pattern_pack
        raise RuntimeError("stop-here")

    monkeypatch.setattr(generate, "_resolve_pattern_pack", fake_resolve)
    monkeypatch.setattr(generate, "load_sections", lambda *a, **k: [object()])
    # pattern pack 'auto' must be dropped before resolving (which would load/raise on missing pack)
    with pytest.raises(Exception) as ei:
        generate.generate_from_chapter_with_run(
            1, count=1, provider=MockLLM({}), settings=_settings(tmp_path), pattern_pack="auto", style_mine=True
        )
    # Either stopped at our fake resolve with None, or earlier for other reasons; never resolved 'auto'.
    assert seen.get("pattern_pack", None) is None, ei.value


def test_api_handout_noop_and_meta(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from darsamooz.web.app import create_app

    c = TestClient(create_app())
    meta = c.get("/api/meta").json()
    assert meta["finder_agents_enabled"] is False and "خاموش" in meta["finder_notice"]
    r = c.post("/api/handout/physics10-riazi-110209/1/analyze", json={})
    assert r.status_code == 200 and r.json().get("noop") is True
    r = c.post("/api/handout/physics10-riazi-110209/1/mine", json={})
    assert r.status_code == 200 and r.json().get("noop") is True
    st = c.get("/api/handout/physics10-riazi-110209/1").json()
    assert st["finder_agents_enabled"] is False and st["pattern_pack"] is None


# ------------------------------------------------------------------ bank


def test_bank_save_and_dedupe_by_normalized_stem(tmp_path):
    from darsamooz import question_bank as qb

    s = _settings(tmp_path)
    r1 = qb.add_questions([_q("اختلاف پتانسیل چیست؟"), _q("یکای چگالی؟")], book_slug="b1", settings=s)
    assert r1 == {"added": 2, "duplicates": 0}
    # همان صورت با ي عربی، فاصلهٔ اضافه و علامت سؤال دیگر → تکراری
    r2 = qb.add_questions([_q("اختلاف  پتانسيل چیست؟  "), _q("سؤال تازه؟")], book_slug="b1", settings=s)
    assert r2 == {"added": 1, "duplicates": 1}
    # کتاب دیگر → تکراری حساب نمی‌شود
    r3 = qb.add_questions([_q("یکای چگالی؟")], book_slug="b2", settings=s)
    assert r3["added"] == 1
    assert qb.count_questions(s) == 4
    assert qb.bank_path(s).name == "question_bank.db"


def test_simple_generation_saved_to_bank(tmp_path):
    from darsamooz import question_bank as qb

    s = _settings(tmp_path)
    llm = MockLLM({"questions": [Q1, Q2]})
    res = generate_simple(s, text=TEXT, label="phys10-ch1", title="فیزیک", chapter=1, count=2,
                          provider=llm, book_slug="physics10-riazi-110209")
    assert len(res.questions) == 2 and res.bank["added"] == 2
    rows = qb.list_questions(s)
    assert len(rows) == 2
    r = rows[0]
    for key in ("book_slug", "book_title", "chapter", "language", "difficulty", "model", "created_at",
                "run_id", "source_quote", "review_status"):
        assert key in r
    assert r["book_slug"] == "physics10-riazi-110209" and r["mode"] == "simple"
    assert r["model"] == "openrouter/mock-model" and r["run_id"] == res.prefix and r["source_quote"]
    # اجرای دوباره همان سؤال‌ها بدون تاریخچه → بانک تکراری‌ها را نادیده می‌گیرد (بازنویسی نمی‌کند)
    res2 = generate_simple(s, text=TEXT, label="phys10-ch1", title="فیزیک", chapter=1, count=2,
                           provider=MockLLM({"questions": [Q1, Q2]}), book_slug="physics10-riazi-110209",
                           use_history=False)
    assert res2.bank["added"] == 0 and res2.bank["duplicates"] == 2
    # با تاریخچه (پیش‌فرض) → همان سؤال‌ها قبل از نمایش رد می‌شوند و بانک دست نمی‌خورد
    res3 = generate_simple(s, text=TEXT, label="phys10-ch1", title="فیزیک", chapter=1, count=2,
                           provider=MockLLM({"questions": [Q1, Q2]}), book_slug="physics10-riazi-110209")
    assert not res3.questions and res3.history_used == 2
    assert all(d["reason"] == "تکراری با سؤال‌های قبلی بانک" for d in res3.dropped)
    assert len(qb.list_questions(s)) == 2


def test_advanced_persist_saved_to_bank(tmp_path):
    from darsamooz import question_bank as qb
    from darsamooz.generate import GenerationResult, persist_generation
    from darsamooz.models import Question
    from darsamooz.runs import RunWriter

    s = _settings(tmp_path)
    run = RunWriter.create(1, settings=s, request={"book_slug": "physics10-riazi-110209", "model": "m"})
    qs = [Question.model_validate(_q("سؤال پیشرفته یک چیست؟", id="a1")),
          Question.model_validate(_q("سؤال پیشرفته دو چیست؟", id="a2"))]
    res = GenerationResult(questions=qs, run=run, metrics={"primary_provider": "openrouter", "primary_model": "m"})
    persist_generation(res, prefix="phys10-ch1", settings=s)
    assert res.metrics["bank_saved"]["added"] == 2
    rows = qb.list_questions(s, book="physics10-riazi-110209")
    assert len(rows) == 2 and rows[0]["mode"] == "advanced" and rows[0]["run_id"] == run.run_id


def test_bank_filters_export_and_delete(tmp_path):
    from darsamooz import question_bank as qb

    s = _settings(tmp_path)
    qb.add_questions([_q("سؤال فصل یک چیست؟")], book_slug="b1", chapter=1, settings=s,
                     created_at="2026-12-01T10:00:00+03:30")
    qb.add_questions([_q("سؤال فصل دو چیست؟", chapter=2)], book_slug="b1", chapter=2, settings=s,
                     created_at="2026-12-05T10:00:00+03:30")
    qb.add_questions([_q("English question here?", chapter=1)], book_slug="b2", settings=s,
                     created_at="2026-12-06T10:00:00+03:30")
    assert qb.count_questions(s, book="b1") == 2
    assert qb.count_questions(s, book="b1", chapter=2) == 1
    assert qb.count_questions(s, date_from="2026-12-05") == 2
    assert qb.count_questions(s, date_to="2026-12-01") == 1
    rows = qb.list_questions(s, date_from="2026-12-05")
    for fmt in ("json", "csv", "md"):
        p = qb.export_records(rows, fmt, tmp_path / f"out.{fmt}")
        assert p.is_file() and p.stat().st_size > 0
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert data["count"] == 2 and data["questions"][0]["bank_id"]
    bid = qb.list_questions(s)[0]["bank_id"]
    assert qb.delete_question(bid, s) is True
    assert qb.delete_question(bid, s) is False
    assert qb.count_questions(s) == 2


def test_import_existing_exports_once(tmp_path):
    from darsamooz import question_bank as qb

    s = _settings(tmp_path)
    (s.exports_dir / "simple-in-the-community-ch2-20261206-185425.json").write_text(
        json.dumps({"mode": "simple", "language": "en", "level": "B1", "provider": "openrouter", "model": "m",
                    "questions": [_q("What is a request?", chapter=2), _q("Which is polite?", chapter=2)]}),
        encoding="utf-8")
    (s.exports_dir / "phys10-ch1.json").write_text(
        json.dumps({"count": 1, "questions": [_q("فیزیک چیست؟")]}), encoding="utf-8")
    (s.exports_dir / "phys10-ch1.generic.json").write_text(json.dumps({"items": []}), encoding="utf-8")
    res = qb.import_exports(s)
    assert res["added"] == 3
    rows = qb.list_questions(s, book="in-the-community", chapter=2)
    assert len(rows) == 2 and rows[0]["language"] == "en" and rows[0]["level"] == "B1"
    assert rows[0]["created_at"].startswith("2026-12-06")
    assert qb.count_questions(s, book="physics10-riazi-110209") == 1
    again = qb.import_exports(s)
    assert again["skipped"] is True
    forced = qb.import_exports(s, force=True)
    assert forced["added"] == 0 and forced["duplicates"] == 3


def test_bank_api_endpoints(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from darsamooz import question_bank as qb
    from darsamooz.web.app import create_app

    s = _settings(tmp_path)
    qb.add_questions([_q("سؤال یک چیست؟"), _q("سؤال دو چیست؟", chapter=2)], book_slug="b1", settings=s)
    c = TestClient(create_app())
    assert c.get("/bank").status_code == 200
    d = c.get("/api/bank").json()
    assert d["count"] == 2 and d["total"] == 2 and len(d["items"]) == 2
    d = c.get("/api/bank", params={"book": "b1", "chapter": 2}).json()
    assert d["count"] == 1 and "chapter=2" in d["downloads"]["csv"]
    assert c.get("/api/bank", params={"date_from": "bad"}).status_code == 400
    for ext in ("json", "csv", "md"):
        r = c.get(f"/api/bank/export.{ext}", params={"book": "b1"})
        assert r.status_code == 200 and r.content
    assert c.get("/api/bank/export.exe").status_code in (400, 404, 422)
    bid = c.get("/api/bank").json()["items"][0]["bank_id"]
    # پیش‌فرض: حذف خاموش است تا تست‌های قدیمی حفظ شوند
    assert c.delete(f"/api/bank/{bid}", params={"confirm": "true"}).status_code == 403
    assert c.get("/api/bank").json()["delete_enabled"] is False
    monkeypatch.setenv("BANK_DELETE_ENABLED", "true")
    assert c.delete(f"/api/bank/{bid}").status_code == 400  # بدون تأیید
    assert c.delete(f"/api/bank/{bid}", params={"confirm": "true"}).status_code == 200
    assert c.get("/api/bank").json()["total"] == 1
    assert c.delete("/api/bank/99999", params={"confirm": "true"}).status_code == 404


def test_cli_bank_list_export(tmp_path, monkeypatch):
    from darsamooz import cli, question_bank as qb

    s = _settings(tmp_path)
    qb.add_questions([_q("سؤال یک چیست؟")], book_slug="b1", settings=s)
    monkeypatch.setattr(cli, "get_settings", lambda: s)
    out = CliRunner().invoke(cli.main, ["bank", "list", "--book", "b1"])
    assert out.exit_code == 0, out.output
    assert "تعداد (با فیلتر): 1" in out.output
    out = CliRunner().invoke(cli.main, ["bank", "export", "--out", str(tmp_path / "bk")])
    assert out.exit_code == 0, out.output
    for ext in ("json", "csv", "md"):
        assert (tmp_path / f"bk.{ext}").is_file()
