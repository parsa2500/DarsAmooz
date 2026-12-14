"""زنجیرهٔ مدل‌های جایگزین با زمان‌سنج، تاریخچهٔ سؤال‌ها، الگوهای آزمون و تنظیمات. LLM کاملاً mock است."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

import pytest

from darsamooz import exam_patterns
from darsamooz.app_settings import (
    AppSettings,
    SettingsError,
    load_app_settings,
    read_overrides,
    reset_app_settings,
    save_app_settings,
    settings_path,
)
from darsamooz.config import Settings
from darsamooz.llm import ChainExhaustedError, ModelChainProvider
from darsamooz.simple import (
    classify_llm_error,
    generate_simple,
    primary_provider,
    run_simple,
)

TEXT = (
    "چگالی یک ماده برابر با جرم واحد حجم آن ماده است و یکای آن در SI کیلوگرم بر متر مکعب است. "
    "برای اندازه‌گیری چگالی یک جسم جامد جرم آن را با ترازو و حجم آن را با استوانه مدرج اندازه می‌گیریم. "
    "اگر جرم جسمی 200 گرم و حجم آن 50 سانتی‌متر مکعب باشد چگالی آن 4 گرم بر سانتی‌متر مکعب است. "
) * 3

Q1 = {
    "stem": "یکای چگالی در SI کدام است؟",
    "options": ["کیلوگرم بر متر مکعب", "گرم بر ثانیه", "نیوتون", "ژول"],
    "correct_index": 0,
    "explanation": "چگالی جرم بر حجم است.",
    "difficulty": "easy",
    "source_quote": "یکای آن در SI کیلوگرم بر متر مکعب است",
}
Q2 = {
    "stem": "حجم جسم جامد با کدام وسیله اندازه‌گیری می‌شود؟",
    "options": ["استوانه مدرج", "ترازو", "دماسنج", "زمان‌سنج"],
    "correct_index": 0,
    "explanation": "حجم را با استوانه مدرج اندازه می‌گیریم.",
    "difficulty": "easy",
    "source_quote": "حجم آن را با استوانه مدرج اندازه می‌گیریم",
}


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        textbooks_dir=tmp_path / "data" / "textbooks",
        uploads_dir=tmp_path / "data" / "uploads",
        extracted_dir=tmp_path / "data" / "extracted",
        exports_dir=tmp_path / "data" / "exports",
        manifests_dir=tmp_path / "data" / "manifests",
    )


class FakeClient:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.last_usage = None

    def complete_json(self, system, user):
        b = self.behaviour
        if isinstance(b, float):
            time.sleep(b)
            return {"questions": [Q1]}
        if isinstance(b, Exception):
            raise b
        return b


def _chain(behaviours: dict, **kw) -> tuple[ModelChainProvider, list[tuple[str, float]]]:
    calls: list[tuple[str, float]] = []

    def factory(model, timeout):
        calls.append((model, timeout))
        return FakeClient(behaviours[model])

    prov = ModelChainProvider(Settings(), list(behaviours), client_factory=factory, **kw)
    return prov, calls


# ------------------------------------------------------------ fallback chain


def test_timeout_switches_to_fallback_and_is_recorded():
    prov, calls = _chain({"slow:free": 2.0, "fast:free": {"questions": [Q2]}}, model_timeout=0.3, total_timeout=10)
    t0 = time.monotonic()
    out = prov.complete_json("s", "u")
    assert time.monotonic() - t0 < 1.5  # منتظر مدل کند نماند
    assert out == {"questions": [Q2]}
    assert [c[0] for c in calls] == ["slow:free", "fast:free"]
    assert prov.last_call["model"] == "fast:free" and prov.last_call["fallback_used"] is True
    assert prov.last_call["fallback_from"] == "slow:free"
    ev = prov.fallback_events[0]
    assert ev["from"] == "slow:free" and ev["to"] == "fast:free" and ev["code"] == "timeout"
    summary = prov.fallback_summary()
    assert summary["fallback_count"] == 1 and summary["models_used"] == ["fast:free"]


def test_429_and_5xx_fall_back_in_order():
    prov, calls = _chain({
        "a:free": RuntimeError("LLM request failed HTTP 429: rate"),
        "b:free": RuntimeError("LLM request failed HTTP 503: down"),
        "c:free": {"questions": [Q1]},
    })
    prov.complete_json("s", "u")
    assert [c[0] for c in calls] == ["a:free", "b:free", "c:free"]
    assert [e["code"] for e in prov.fallback_events] == ["quota", "upstream"]


def test_429_does_not_fall_back_when_disabled():
    prov, calls = _chain(
        {"a:free": RuntimeError("LLM request failed HTTP 429: x"), "b:free": {"questions": [Q1]}},
        fallback_on_rate_limit=False,
    )
    with pytest.raises(ChainExhaustedError) as ei:
        prov.complete_json("s", "u")
    assert len(calls) == 1 and ei.value.all_rate_limited
    err = classify_llm_error(ei.value)
    assert err.status == 429 and "۴۲۹" in err.message_fa and "a:free" in err.message_fa


def test_auth_error_stops_chain():
    prov, calls = _chain({"a:free": RuntimeError("LLM request failed HTTP 401: bad key"), "b:free": {"questions": [Q1]}})
    with pytest.raises(ChainExhaustedError):
        prov.complete_json("s", "u")
    assert len(calls) == 1


def test_all_models_fail_gives_persian_list():
    prov, _ = _chain({
        "a:free": RuntimeError("LLM request failed HTTP 500: x"),
        "b:free": RuntimeError("LLM did not return valid JSON: zz"),
    })
    with pytest.raises(ChainExhaustedError) as ei:
        prov.complete_json("s", "u")
    err = classify_llm_error(ei.value)
    assert err.code == "chain" and "a:free" in err.message_fa and "b:free" in err.message_fa


def test_total_timeout_caps_each_model_timeout():
    t = {"now": 0.0}

    def clock():
        return t["now"]

    def factory(model, timeout):
        t["now"] += timeout  # هر مدل کل مهلتش را مصرف می‌کند و خطا می‌دهد
        return FakeClient(RuntimeError("LLM request failed HTTP 503: x"))

    prov = ModelChainProvider(Settings(), ["a", "b", "c"], model_timeout=40, total_timeout=60,
                              client_factory=factory, clock=clock)
    with pytest.raises(ChainExhaustedError) as ei:
        prov.complete_json("s", "u")
    codes = [a["code"] for a in ei.value.attempts]
    assert codes == ["upstream", "upstream", "skipped"]


def test_single_model_chain_keeps_original_error():
    prov, _ = _chain({"a:free": RuntimeError("LLM request failed HTTP 429: x")})
    with pytest.raises(RuntimeError) as ei:
        prov.complete_json("s", "u")
    assert not isinstance(ei.value, ChainExhaustedError)
    assert classify_llm_error(ei.value).code == "quota"


def test_primary_provider_builds_chain_from_settings(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-not-a-real-key")
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_MODEL", "x/primary:free")
    monkeypatch.delenv("LLM_FALLBACK_PROVIDER", raising=False)
    app = AppSettings(primary_model="x/primary:free", fallback_models=["y/fb:free", "z/fb:free"],
                      model_timeout_seconds=33, total_timeout_seconds=99, temperature=1.1, top_p=0.9)
    prov = primary_provider(Settings(), app=app)
    assert isinstance(prov, ModelChainProvider)
    assert prov.models == ["x/primary:free", "y/fb:free", "z/fb:free"]
    assert prov.model_timeout == 33 and prov.total_timeout == 99 and prov.temperature == 1.1
    app.fallback_enabled = False
    assert primary_provider(Settings(), app=app).models == ["x/primary:free"]
    # مدل انتخابی کاربر (UI/CLI) مدل اصلی زنجیره می‌شود
    assert primary_provider(Settings(), model="u/m:free", app=app).models == ["u/m:free"]


def test_openai_provider_sends_temperature_and_top_p(monkeypatch):
    import httpx

    from darsamooz.config import ProviderSettingsView
    from darsamooz.llm import OpenAICompatibleProvider

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-not-a-real-key")
    seen = {}

    class FakeHTTP:
        def __init__(self, timeout):
            seen["timeout"] = timeout

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers, json):
            seen["payload"] = json
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"questions": []}'}}]})

    monkeypatch.setattr("darsamooz.llm.httpx.Client", FakeHTTP)
    view = ProviderSettingsView(Settings(), "openrouter", model_override="m:free")
    p = OpenAICompatibleProvider(view, model_override="m:free", timeout=12, temperature=0.9, top_p=0.8)
    p.complete_json("s", "u")
    assert seen["timeout"] == 12
    assert seen["payload"]["temperature"] == 0.9 and seen["payload"]["top_p"] == 0.8


def test_hard_deadline_stops_keepalive_trickle(monkeypatch):
    """OpenRouter هنگام انتظار فاصلهٔ خالی می‌فرستد؛ read timeout معمولی نمی‌خورد ولی مهلت سخت باید بخورد."""
    import httpx

    from darsamooz.config import ProviderSettingsView
    from darsamooz.llm import OpenAICompatibleProvider

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-not-a-real-key")

    class Trickle(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(50):
                time.sleep(0.05)
                yield b" "
            yield json.dumps({"choices": [{"message": {"content": json.dumps({"questions": []})}}]}).encode()

    real_client = httpx.Client

    def fake_client(timeout):
        return real_client(transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=Trickle())), timeout=timeout)

    monkeypatch.setattr("darsamooz.llm.httpx.Client", fake_client)
    view = ProviderSettingsView(Settings(), "openrouter", model_override="m:free")
    p = OpenAICompatibleProvider(view, model_override="m:free", timeout=0.5, hard_deadline=True)
    t0 = time.monotonic()
    with pytest.raises(httpx.ReadTimeout):
        p.complete_json("s", "u")
    assert time.monotonic() - t0 < 1.5
    p2 = OpenAICompatibleProvider(view, model_override="m:free", timeout=10, hard_deadline=True)
    assert p2.complete_json("s", "u") == {"questions": []}


# ------------------------------------------------------------ simple + chain + bank


def test_generate_simple_shows_fallback_and_saves_real_model(tmp_path, monkeypatch):
    from darsamooz import question_bank as qb

    s = _settings(tmp_path)
    prov, _ = _chain({"main:free": 2.0, "backup:free": {"questions": [Q1, Q2]}}, model_timeout=0.2)
    res = generate_simple(s, text=TEXT, label="t", title="t", count=2, provider=prov, book_slug="bookx")
    assert len(res.questions) == 2
    assert res.model_used == "backup:free"
    assert res.fallback_messages and "main:free" in res.fallback_messages[0] and "backup:free" in res.fallback_messages[0]
    summ = res.summary()
    assert summ["fallback_used"] is True and summ["model_used"] == "backup:free"
    rows = qb.list_questions(s)
    assert {r["model"] for r in rows} == {"openrouter/backup:free"}
    assert all("model:backup:free" in r["question"]["tags"] for r in rows)


class CapturingLLM:
    provider_label = "openrouter"
    model_label = "mock-model"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts: list[tuple[str, str]] = []

    def complete_json(self, system, user):
        self.prompts.append((system, user))
        return self.responses.pop(0)


def test_history_is_injected_and_old_questions_kept(tmp_path):
    from darsamooz import question_bank as qb

    s = _settings(tmp_path)
    first = CapturingLLM({"questions": [Q1]})
    r1 = generate_simple(s, text=TEXT, label="t", title="t", count=1, provider=first, book_slug="bk")
    assert len(r1.questions) == 1 and r1.history_used == 0
    assert "ALREADY ASKED" not in first.prompts[0][1]
    second = CapturingLLM({"questions": [Q1, Q2]})
    r2 = generate_simple(s, text=TEXT, label="t", title="t", count=2, provider=second, book_slug="bk")
    user = second.prompts[0][1]
    assert "ALREADY ASKED" in user and Q1["stem"] in user
    assert r2.history_used == 1
    assert [q.stem for q in r2.questions] == [Q2["stem"]]
    assert any(d["reason"] == "تکراری با سؤال‌های قبلی بانک" for d in r2.dropped)
    stems = {r["question"]["stem"] for r in qb.list_questions(s)}
    assert stems == {Q1["stem"], Q2["stem"]}  # سؤال قدیمی حفظ شد
    runs = qb.list_runs(s)
    assert len(runs) == 2 and {r["run_id"] for r in runs} == {r1.prefix, r2.prefix}
    assert qb.count_questions(s, run_id=r1.prefix) == 1


def test_history_count_and_disable(tmp_path):
    from darsamooz import question_bank as qb

    s = _settings(tmp_path)
    qs = [{**Q1, "stem": f"سؤال شماره {i} دربارهٔ چگالی چیست؟"} for i in range(5)]
    qb.add_questions(qs, book_slug="bk", settings=s, chapter=1)
    assert len(qb.recent_stems("bk", 1, limit=3, settings=s)) == 3
    llm = CapturingLLM({"questions": [Q2]})
    app = AppSettings(history_count=2)
    generate_simple(s, text=TEXT, label="t", title="t", count=1, provider=llm, book_slug="bk", app=app)
    assert llm.prompts[0][1].count("سؤال شماره") == 2
    llm2 = CapturingLLM({"questions": [{**Q2, "stem": "ترازو برای اندازه‌گیری کدام کمیت است؟"}]})
    generate_simple(s, text=TEXT, label="t", title="t", count=1, provider=llm2, book_slug="bk", app=app, use_history=False)
    assert "ALREADY ASKED" not in llm2.prompts[0][1]


def test_plan_in_prompt_and_pattern_tag(tmp_path):
    llm = CapturingLLM({"questions": []})
    app = AppSettings(exam_style="konkur")
    # اول پلن را از پرامپت بخوانیم، بعد جواب را با pattern_id همان پلن بدهیم
    empty = run_simple(TEXT, provider=llm, count=2, app=app, rng=random.Random(1))
    assert not empty.questions
    system, user = llm.prompts[0]
    assert "EXAM STYLE RULES" in system and "Konkur" in system
    assert "QUESTION PLAN" in user and "pattern_id=" in user
    pid = user.split("pattern_id=")[1].split(" ")[0]
    llm2 = CapturingLLM({"questions": [{**Q1, "pattern_id": pid, "question_type": "concept"}]})
    res = run_simple(TEXT, provider=llm2, count=1, app=app, rng=random.Random(1))
    tags = res.questions[0].tags
    assert f"exam_pattern:{pid}" in tags and "qtype:concept" in tags and "style:konkur" in tags
    assert res.patterns_used == [pid] and res.exam_style == "konkur" and res.subject == "physics"
    # pattern_id ساختگی که در پلن نبوده برچسب نمی‌گیرد
    llm3 = CapturingLLM({"questions": [{**Q1, "pattern_id": "made.up"}]})
    res3 = run_simple(TEXT, provider=llm3, count=1, app=app, rng=random.Random(1))
    assert not any(t.startswith("exam_pattern:") for t in res3.questions[0].tags)


def test_patterns_disabled_means_no_plan():
    llm = CapturingLLM({"questions": [Q1]})
    run_simple(TEXT, provider=llm, count=1, app=AppSettings(patterns_enabled=False))
    system, user = llm.prompts[0]
    assert "QUESTION PLAN" not in user and "EXAM STYLE RULES" not in system


# ------------------------------------------------------------ pattern files


def test_repo_pattern_files_are_valid_and_sourced():
    files = exam_patterns.load_pattern_files()
    ids = {f["id"] for f in files}
    assert {"konkur", "nahayi", "general_mcq", "cefr_english", "physics"} <= ids
    total = 0
    for f in files:
        assert f["sources"] and all(s["url"].startswith("http") for s in f["sources"])
        for p in f["patterns"]:
            total += 1
            assert p["question_type"] in AppSettings().question_types
            assert p["sources"], p["id"]
    assert total >= 40
    raw = (exam_patterns.patterns_dir() / "konkur.json").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")


def test_collect_by_style_language_subject():
    _, konkur_phys, _ = exam_patterns.collect("konkur", "fa", "physics")
    ids = {p["id"] for p in konkur_phys}
    assert any(i.startswith("konkur.") for i in ids) and any(i.startswith("physics.") for i in ids)
    _, konkur_gen, _ = exam_patterns.collect("konkur", "fa", "general")
    assert not any(p["id"].startswith("physics.") for p in konkur_gen)
    rules, cefr, _ = exam_patterns.collect("cefr", "en", "english")
    assert cefr and all(p["id"].startswith("cefr.") for p in cefr) and rules
    assert exam_patterns.resolve_style("auto", "fa") == "konkur"
    assert exam_patterns.resolve_style("nahayi", "en") == "cefr"


def test_select_plan_rotation_and_filters():
    pats = [
        {"id": "a", "question_type": "concept", "instruction": "x"},
        {"id": "b", "question_type": "calculation", "instruction": "x", "needs_numbers": True},
        {"id": "c", "question_type": "trap", "instruction": "x", "allows_negative": True},
        {"id": "d", "question_type": "trap", "instruction": "x", "allows_negative": True},
    ]
    plan = exam_patterns.select_plan(pats, 4, has_numbers=False, rng=random.Random(0))
    assert "b" not in {p["id"] for p in plan}
    assert sum(1 for p in plan if p.get("allows_negative")) <= 1
    plan = exam_patterns.select_plan(pats, 2, question_types=["concept", "calculation"], rng=random.Random(0))
    assert {p["id"] for p in plan} == {"a", "b"}
    plan = exam_patterns.select_plan(pats, 1, usage={"a": 5, "b": 5, "c": 0, "d": 5}, rng=random.Random(0))
    assert plan[0]["id"] == "c"  # کم‌استفاده‌ترین الگو اول


def test_invalid_pattern_file_is_skipped(tmp_path):
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "nosrc.json").write_text(json.dumps({
        "id": "x", "exam_styles": ["konkur"], "languages": ["fa"], "sources": [],
        "patterns": [{"id": "p", "name_fa": "پ", "question_type": "concept", "instruction": "i", "sources": ["s"]}],
    }), encoding="utf-8")
    good = {
        "id": "ok", "exam_styles": ["konkur"], "languages": ["fa"],
        "sources": [{"id": "s", "url": "https://example.org"}],
        "patterns": [{"id": "p", "name_fa": "پ", "question_type": "concept", "instruction": "i", "sources": ["s"]}],
    }
    (tmp_path / "ok.json").write_text(json.dumps(good), encoding="utf-8")
    files = exam_patterns.load_pattern_files(tmp_path)
    assert [f["id"] for f in files] == ["ok"]


# ------------------------------------------------------------ settings


def test_settings_env_defaults_and_save_load(monkeypatch):
    monkeypatch.setenv("LLM_MODEL_TIMEOUT_SECONDS", "25")
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "a/b:free, c/d:free")
    s = load_app_settings()
    assert s.model_timeout_seconds == 25 and s.fallback_models == ["a/b:free", "c/d:free"]
    s2 = save_app_settings({"model_timeout_seconds": 40, "fallback_models": "x/y:free\nx/y:free\nz/w:free",
                            "exam_style": "nahayi", "temperature": "1.2", "history_count": 10})
    assert s2.model_timeout_seconds == 40 and s2.fallback_models == ["x/y:free", "z/w:free"]
    assert s2.exam_style == "nahayi" and s2.temperature == 1.2 and s2.history_count == 10
    assert load_app_settings().model_timeout_seconds == 40
    raw = settings_path().read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert set(json.loads(raw)) <= set(AppSettings().to_dict())
    s3 = reset_app_settings()
    assert s3.model_timeout_seconds == 25 and read_overrides() == {}


@pytest.mark.parametrize("patch", [
    {"OPENROUTER_API_KEY": "sk-or-123"},
    {"model_timeout_seconds": 1},
    {"temperature": 5},
    {"exam_style": "toefl"},
    {"question_types": ["poetry"]},
    {"primary_model": "bad model id with spaces"},
])
def test_settings_rejects_bad_values_and_secrets(patch):
    with pytest.raises((SettingsError, ValueError)):
        save_app_settings(patch)
    assert not settings_path().exists()


@pytest.mark.finder_disabled
def test_finder_flag_follows_settings_file():
    from darsamooz.finder import finder_agents_enabled

    assert finder_agents_enabled() is False
    save_app_settings({"finder_agents_enabled": True})
    assert finder_agents_enabled() is True
    save_app_settings({"finder_agents_enabled": False})
    assert finder_agents_enabled() is False


def test_settings_api_and_pages(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from darsamooz.web.app import create_app

    c = TestClient(create_app())
    assert c.get("/settings").status_code == 200 and "تنظیمات" in c.get("/settings").text
    d = c.get("/api/settings").json()
    assert d["values"]["fallback_enabled"] is True and d["patterns"]["total_patterns"] >= 40
    assert "OPENROUTER_API_KEY" not in json.dumps(d["values"])
    r = c.put("/api/settings", json={"model_timeout_seconds": 45, "exam_style": "general"})
    assert r.status_code == 200 and r.json()["values"]["model_timeout_seconds"] == 45
    assert c.put("/api/settings", json={"OPENROUTER_API_KEY": "x"}).status_code == 400
    assert c.put("/api/settings", json={"exam_style": "zzz"}).status_code == 400
    meta = c.get("/api/meta").json()
    assert meta["app_settings"]["exam_style"] == "general" and meta["app_settings"]["models_chain"]
    assert c.post("/api/settings/reset").json()["values"]["exam_style"] == "auto"
    assert c.get("/api/bank/runs").json()["count"] == 0
