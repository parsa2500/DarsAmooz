"""تنظیمات قابل‌ویرایش برنامه (غیرمحرمانه): مدل‌ها، جایگزین‌ها، زمان‌سنج، خلاقیت، تاریخچه و الگوها.

اولویت مقدارها:  data/settings.json (صفحهٔ /settings)  >  متغیرهای .env  >  پیش‌فرض کد.
در این فایل هرگز کلید API ذخیره نمی‌شود؛ فقط فیلدهای فهرست‌شده در SETTINGS_FIELDS پذیرفته می‌شوند.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

SETTINGS_FILENAME = "settings.json"

# مدل‌های رایگان OpenRouter که در ۲۳ آذر ۱۴۰۵ (۱۴ دسامبر ۲۰۲۶) در models API وجود داشتند.
# ترتیب بر اساس آزمایش واقعی همان روز: gemma-4 هر دو بارها خطای ۴۲۹ (محدودیت upstream) دادند، پس آخر فهرست‌اند.
DEFAULT_FALLBACK_MODELS: list[str] = [
    "nvidia/nemotron-3.5-super-vl:free",
    "meta/muse-ember-1.1:free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
]
DEFAULT_PRIMARY_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"

EXAM_STYLES = ("auto", "konkur", "nahayi", "general", "cefr")
EXAM_STYLE_LABEL_FA = {
    "auto": "خودکار (فارسی ← کنکور، انگلیسی ← CEFR)",
    "konkur": "کنکور سراسری",
    "nahayi": "امتحان نهایی / مدرسه",
    "general": "عمومی (اصول استاندارد تست‌نویسی)",
    "cefr": "زبان انگلیسی (CEFR / IELTS)",
}
QUESTION_TYPES = ("concept", "calculation", "trap", "application", "inference", "comparison", "vocabulary", "grammar", "reading")
QUESTION_TYPE_LABEL_FA = {
    "concept": "مفهومی",
    "calculation": "محاسباتی",
    "trap": "تله‌دار (دام تستی)",
    "application": "کاربردی / موقعیت تازه",
    "inference": "استنباطی",
    "comparison": "مقایسه‌ای",
    "vocabulary": "واژگان (انگلیسی)",
    "grammar": "گرامر (انگلیسی)",
    "reading": "درک مطلب (انگلیسی)",
}

_TRUE = {"1", "true", "yes", "on", "enable", "enabled"}
_FALSE = {"0", "false", "no", "off", "disable", "disabled"}
_MODEL_RE = re.compile(r"^[A-Za-z0-9~][A-Za-z0-9._:/~+-]{1,120}$")


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def settings_path() -> Path:
    """DARSAMOOZ_SETTINGS_PATH (برای تست‌ها) یا data/settings.json در ریشهٔ پروژه."""
    override = (os.environ.get("DARSAMOOZ_SETTINGS_PATH") or "").strip()
    if override:
        return Path(override)
    return project_root() / "data" / SETTINGS_FILENAME


def _env(name: str) -> str | None:
    v = os.environ.get(name)
    if v is None or not str(v).strip():
        return None
    return str(v).strip()


def _env_bool(name: str, default: bool) -> bool:
    v = (_env(name) or "").lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name) or default)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(_env(name) or default))
    except ValueError:
        return default


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = _env(name)
    if raw is None:
        return list(default)
    if raw.lower() in {"none", "off", "-"}:
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


@dataclass
class AppSettings:
    # مدل‌ها و جایگزین‌ها (همه روی همان ارائه‌دهنده، پیش‌فرض OpenRouter)
    primary_model: str = DEFAULT_PRIMARY_MODEL
    fallback_enabled: bool = True
    fallback_models: list[str] = field(default_factory=lambda: list(DEFAULT_FALLBACK_MODELS))
    model_timeout_seconds: float = 120.0
    total_timeout_seconds: float = 420.0
    fallback_on_rate_limit: bool = True
    fallback_on_bad_json: bool = True
    # خلاقیت
    temperature: float = 0.8
    top_p: float = 0.95
    question_types: list[str] = field(default_factory=lambda: list(QUESTION_TYPES))
    # تاریخچه (سؤال‌های قدیمی)
    history_enabled: bool = True
    history_count: int = 40
    bank_delete_enabled: bool = False
    # الگوهای آزمون
    patterns_enabled: bool = True
    exam_style: str = "auto"
    # ایجنت‌های یابنده (جست‌وجوی وب) — پیش‌فرض خاموش
    finder_agents_enabled: bool = False

    def models_chain(self) -> list[str]:
        chain = [self.primary_model]
        if self.fallback_enabled:
            chain += self.fallback_models
        out: list[str] = []
        for m in chain:
            if m and m not in out:
                out.append(m)
        return out

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


SETTINGS_FIELDS = tuple(AppSettings.__dataclass_fields__.keys())

# نام متغیر .env برای هر تنظیم (برای نمایش در صفحه تنظیمات)
ENV_NAMES = {
    "primary_model": "OPENROUTER_MODEL",
    "fallback_enabled": "LLM_FALLBACK_ENABLED",
    "fallback_models": "LLM_FALLBACK_MODELS",
    "model_timeout_seconds": "LLM_MODEL_TIMEOUT_SECONDS",
    "total_timeout_seconds": "LLM_TOTAL_TIMEOUT_SECONDS",
    "fallback_on_rate_limit": "LLM_FALLBACK_ON_429",
    "fallback_on_bad_json": "LLM_FALLBACK_ON_BAD_JSON",
    "temperature": "LLM_TEMPERATURE",
    "top_p": "LLM_TOP_P",
    "question_types": "QUESTION_TYPES",
    "history_enabled": "QUESTION_HISTORY_ENABLED",
    "history_count": "QUESTION_HISTORY_COUNT",
    "bank_delete_enabled": "BANK_DELETE_ENABLED",
    "patterns_enabled": "EXAM_PATTERNS_ENABLED",
    "exam_style": "EXAM_STYLE",
    "finder_agents_enabled": "FINDER_AGENTS_ENABLED",
}


def env_defaults() -> AppSettings:
    """تنظیمات بر اساس .env (بدون data/settings.json)."""
    d = AppSettings()
    return AppSettings(
        primary_model=_env("OPENROUTER_MODEL") or d.primary_model,
        fallback_enabled=_env_bool("LLM_FALLBACK_ENABLED", d.fallback_enabled),
        fallback_models=_env_list("LLM_FALLBACK_MODELS", d.fallback_models),
        model_timeout_seconds=_env_float("LLM_MODEL_TIMEOUT_SECONDS", d.model_timeout_seconds),
        total_timeout_seconds=_env_float("LLM_TOTAL_TIMEOUT_SECONDS", d.total_timeout_seconds),
        fallback_on_rate_limit=_env_bool("LLM_FALLBACK_ON_429", d.fallback_on_rate_limit),
        fallback_on_bad_json=_env_bool("LLM_FALLBACK_ON_BAD_JSON", d.fallback_on_bad_json),
        temperature=_env_float("LLM_TEMPERATURE", d.temperature),
        top_p=_env_float("LLM_TOP_P", d.top_p),
        question_types=_env_list("QUESTION_TYPES", d.question_types),
        history_enabled=_env_bool("QUESTION_HISTORY_ENABLED", d.history_enabled),
        history_count=_env_int("QUESTION_HISTORY_COUNT", d.history_count),
        bank_delete_enabled=_env_bool("BANK_DELETE_ENABLED", d.bank_delete_enabled),
        patterns_enabled=_env_bool("EXAM_PATTERNS_ENABLED", d.patterns_enabled),
        exam_style=(_env("EXAM_STYLE") or d.exam_style).lower(),
        finder_agents_enabled=_env_bool("FINDER_AGENTS_ENABLED", d.finder_agents_enabled),
    )


class SettingsError(ValueError):
    """مقدار نامعتبر در تنظیمات (پیام فارسی)."""


def _as_bool(v: Any, name: str) -> bool:
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    raise SettingsError(f"مقدار «{name}» باید روشن/خاموش باشد.")


def _as_list(v: Any) -> list[str]:
    if isinstance(v, str):
        v = re.split(r"[,\n]", v)
    if not isinstance(v, (list, tuple)):
        raise SettingsError("فهرست نامعتبر است.")
    return [str(x).strip() for x in v if str(x).strip()]


def validate_patch(patch: dict[str, Any]) -> dict[str, Any]:
    """فقط فیلدهای مجاز، با بررسی نوع و بازه. کلید/رمز پذیرفته نمی‌شود."""
    if not isinstance(patch, dict):
        raise SettingsError("ورودی تنظیمات باید یک شیء JSON باشد.")
    unknown = [k for k in patch if k not in SETTINGS_FIELDS]
    if unknown:
        raise SettingsError("فیلد ناشناخته در تنظیمات: " + "، ".join(sorted(unknown)))
    out: dict[str, Any] = {}
    for k, v in patch.items():
        if k == "primary_model":
            m = str(v).strip()
            if not _MODEL_RE.match(m):
                raise SettingsError("شناسهٔ مدل اصلی نامعتبر است.")
            out[k] = m
        elif k == "fallback_models":
            models = _as_list(v)
            for m in models:
                if not _MODEL_RE.match(m):
                    raise SettingsError(f"شناسهٔ مدل جایگزین نامعتبر است: {m[:60]}")
            if len(models) > 10:
                raise SettingsError("حداکثر ۱۰ مدل جایگزین.")
            seen: list[str] = []
            for m in models:
                if m not in seen:
                    seen.append(m)
            out[k] = seen
        elif k in ("model_timeout_seconds", "total_timeout_seconds"):
            try:
                f = float(v)
            except (TypeError, ValueError) as exc:
                raise SettingsError("زمان باید عدد (ثانیه) باشد.") from exc
            if not 5 <= f <= 900:
                raise SettingsError("زمان هر مدل/کل باید بین ۵ تا ۹۰۰ ثانیه باشد.")
            out[k] = f
        elif k == "temperature":
            f = float(v)
            if not 0 <= f <= 2:
                raise SettingsError("temperature باید بین ۰ تا ۲ باشد.")
            out[k] = f
        elif k == "top_p":
            f = float(v)
            if not 0 < f <= 1:
                raise SettingsError("top_p باید بیشتر از ۰ و حداکثر ۱ باشد.")
            out[k] = f
        elif k == "history_count":
            n = int(float(v))
            if not 0 <= n <= 300:
                raise SettingsError("تعداد سؤال‌های تاریخچه باید بین ۰ تا ۳۰۰ باشد.")
            out[k] = n
        elif k == "exam_style":
            s = str(v).strip().lower()
            if s not in EXAM_STYLES:
                raise SettingsError("سبک آزمون نامعتبر است.")
            out[k] = s
        elif k == "question_types":
            types = _as_list(v)
            bad = [t for t in types if t not in QUESTION_TYPES]
            if bad:
                raise SettingsError("نوع سؤال نامعتبر: " + "، ".join(bad))
            if not types:
                raise SettingsError("دست‌کم یک نوع سؤال را انتخاب کنید.")
            out[k] = types
        else:  # بولی‌ها
            out[k] = _as_bool(v, k)
    return out


def read_overrides(path: Path | None = None) -> dict[str, Any]:
    p = Path(path) if path else settings_path()
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    clean = {k: v for k, v in raw.items() if k in SETTINGS_FIELDS}
    try:
        return validate_patch(clean)
    except (SettingsError, ValueError, TypeError):
        # یک مقدار خراب نباید کل برنامه را بخواباند؛ مقدارهای سالم را نگه می‌داریم
        good: dict[str, Any] = {}
        for k, v in clean.items():
            try:
                good.update(validate_patch({k: v}))
            except (SettingsError, ValueError, TypeError):
                continue
        return good


def load_app_settings(path: Path | None = None) -> AppSettings:
    base = env_defaults().to_dict()
    base.update(read_overrides(path))
    s = AppSettings(**base)
    if s.total_timeout_seconds < s.model_timeout_seconds:
        s.total_timeout_seconds = s.model_timeout_seconds
    return s


def save_app_settings(patch: dict[str, Any], path: Path | None = None) -> AppSettings:
    """ادغام patch با فایل فعلی و ذخیرهٔ اتمیک (UTF-8 بدون BOM)."""
    clean = validate_patch(patch)
    p = Path(path) if path else settings_path()
    current = read_overrides(p)
    current.update(clean)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".json", dir=str(p.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(current, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    return load_app_settings(p)


def reset_app_settings(path: Path | None = None) -> AppSettings:
    """برگشت به مقدارهای .env: فایل تنظیمات خالی می‌شود (حذف نمی‌شود)."""
    p = Path(path) if path else settings_path()
    if p.exists():
        p.write_text("{}\n", encoding="utf-8")
    return load_app_settings(p)


def describe_settings(s: AppSettings | None = None) -> dict[str, Any]:
    """برای API/صفحه تنظیمات: مقدار فعلی، مقدار .env و منبع هر فیلد."""
    s = s or load_app_settings()
    env = env_defaults().to_dict()
    over = read_overrides()
    return {
        "values": s.to_dict(),
        "env_defaults": env,
        "overridden": sorted(over.keys()),
        "env_names": ENV_NAMES,
        "settings_path": str(settings_path()),
        "exam_styles": [{"id": k, "label_fa": EXAM_STYLE_LABEL_FA[k]} for k in EXAM_STYLES],
        "question_types": [{"id": k, "label_fa": QUESTION_TYPE_LABEL_FA[k]} for k in QUESTION_TYPES],
        "default_fallback_models": list(DEFAULT_FALLBACK_MODELS),
        "models_chain": s.models_chain(),
    }
