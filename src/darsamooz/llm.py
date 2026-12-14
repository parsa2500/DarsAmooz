from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from typing import Any

import httpx

from darsamooz.config import ProviderSettingsView, Settings, get_settings

logger = logging.getLogger(__name__)

_HTTP_STATUS_RE = re.compile(r"HTTP\s+(\d{3})", re.IGNORECASE)


def is_fallback_worthy(exc: BaseException) -> bool:
    """True for quota/rate-limit, 5xx, timeouts, transport, and other LLM API failures.

    Does NOT treat local validation / JSON-parse / empty-content as API errors —
    those mean the request reached a model and returned something unusable.
    """
    if isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.TransportError,
            httpx.NetworkError,
            httpx.ConnectError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return True

    msg = str(exc)
    lower = msg.lower()

    # Explicit HTTP status from our OpenAICompatibleProvider raise path
    m = _HTTP_STATUS_RE.search(msg)
    if m:
        code = int(m.group(1))
        # Any HTTP API error from the primary (4xx/5xx) is fallback-worthy,
        # including 429 quota/rate limit and 5xx.
        if code >= 400:
            return True

    # Common quota / rate / overload phrasing without a status code
    for needle in (
        "rate limit",
        "quota",
        "resource_exhausted",
        "too many requests",
        "overloaded",
        "temporarily unavailable",
        "service unavailable",
        "gateway timeout",
        "bad gateway",
        "timed out",
        "timeout",
        "connection reset",
        "connection refused",
        "llm request failed",
    ):
        if needle in lower:
            return True

    return False


class LLMProvider(ABC):
    @abstractmethod
    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        """Return parsed JSON object from the model."""


class OpenAICompatibleProvider(LLMProvider):
    def __init__(
        self,
        settings: Settings | ProviderSettingsView | None = None,
        *,
        model_override: str | None = None,
        timeout: float = 120.0,
        temperature: float = 0.4,
        top_p: float | None = None,
        hard_deadline: bool = False,
    ):
        self.settings = settings or get_settings()
        # hard_deadline: کل درخواست (نه فقط فاصلهٔ بین بایت‌ها) باید در timeout تمام شود.
        # OpenRouter هنگام انتظار برای مدل فاصلهٔ خالی (keep-alive) می‌فرستد و read timeout معمولی هیچ‌وقت نمی‌خورد.
        self.hard_deadline = hard_deadline
        self._model_override = (model_override or "").strip() or None
        self.timeout = float(timeout)
        self.temperature = float(temperature)
        self.top_p = top_p
        self.last_usage: dict[str, Any] | None = None
        self.last_call: dict[str, Any] | None = None
        self.call_history: list[dict[str, Any]] = []

    @property
    def provider_label(self) -> str:
        return self.settings.provider_name

    @property
    def model_label(self) -> str:
        if self._model_override:
            return self._model_override
        return self.settings.model

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        if not self.settings.api_key:
            raise RuntimeError(
                f"No API key configured for provider {self.settings.provider_name!r}. "
                "Set GEMINI_API_KEY / OPENROUTER_API_KEY / OPENAI_API_KEY."
            )
        headers = {
            "Authorization": f"Bearer {self.settings.api_key}",
            "Content-Type": "application/json",
        }
        # OpenRouter optionally uses these; harmless elsewhere
        if self.settings.provider_name == "openrouter":
            headers.setdefault("HTTP-Referer", "https://github.com/local/darsamooz")
            headers.setdefault("X-Title", "DarsAmooz")

        model = self.model_label
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
        }
        if self.top_p is not None:
            payload["top_p"] = float(self.top_p)
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        self.last_usage = None
        self.last_call = {
            "provider": self.provider_label,
            "model": model,
            "fallback_used": False,
            "fallback_from": None,
            "fallback_reason": None,
        }
        if self.hard_deadline:
            data = self._post_with_deadline(url, headers, payload)
        else:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, headers=headers, json=payload)
                if resp.status_code >= 400:
                    raise RuntimeError(
                        f"LLM request failed HTTP {resp.status_code}: {resp.text[:500]}"
                    )
                data = resp.json()
        usage = data.get("usage")
        if isinstance(usage, dict):
            self.last_usage = {
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "total_tokens": usage.get("total_tokens"),
            }
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected LLM payload: {data!r}") from exc
        if not content or not str(content).strip():
            raise RuntimeError("LLM returned empty content")
        text = str(content).strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:].strip()
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"LLM did not return valid JSON: {text[:400]}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("LLM JSON root must be an object")
        self.call_history.append(dict(self.last_call))
        return parsed

    def _post_with_deadline(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> Any:
        import time as _time

        deadline = _time.monotonic() + self.timeout
        with httpx.Client(timeout=self.timeout) as client:
            with client.stream("POST", url, headers=headers, json=payload) as resp:
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    buf.extend(chunk)
                    if _time.monotonic() > deadline:
                        raise httpx.ReadTimeout(f"model did not answer within {self.timeout:.0f}s (timed out)")
                text = buf.decode("utf-8", errors="replace")
                if resp.status_code >= 400:
                    raise RuntimeError(f"LLM request failed HTTP {resp.status_code}: {text[:500]}")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Unexpected LLM payload: {text[:300]!r}") from exc


class FallbackLLMProvider(LLMProvider):
    """Try primary; on API/transport errors, visibly fall back to secondary.

    Visibility: warning log + last_call / call_history / fallback_summary for
    run items, metrics.json, and the web UI.
    """

    def __init__(
        self,
        primary: LLMProvider,
        fallback: LLMProvider,
        *,
        primary_name: str,
        primary_model: str,
        fallback_name: str,
        fallback_model: str,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.primary_name = primary_name
        self.primary_model = primary_model
        self.fallback_name = fallback_name
        self.fallback_model = fallback_model
        self.last_usage: dict[str, Any] | None = None
        self.last_call: dict[str, Any] | None = None
        self.call_history: list[dict[str, Any]] = []

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        try:
            result = self.primary.complete_json(system, user)
            usage = getattr(self.primary, "last_usage", None)
            call = {
                "provider": self.primary_name,
                "model": getattr(self.primary, "model_label", self.primary_model),
                "fallback_used": False,
                "fallback_from": None,
                "fallback_reason": None,
            }
            self.last_usage = usage
            self.last_call = call
            self.call_history.append(dict(call))
            return result
        except Exception as primary_exc:
            if not is_fallback_worthy(primary_exc):
                raise
            reason = f"{type(primary_exc).__name__}: {primary_exc}"
            logger.warning(
                "LLM primary provider %s/%s failed (%s); falling back to %s/%s",
                self.primary_name,
                self.primary_model,
                reason[:300],
                self.fallback_name,
                self.fallback_model,
            )
            try:
                result = self.fallback.complete_json(system, user)
            except Exception as fallback_exc:
                raise RuntimeError(
                    "LLM primary and fallback both failed. "
                    f"Primary ({self.primary_name}/{self.primary_model}): {primary_exc}. "
                    f"Fallback ({self.fallback_name}/{self.fallback_model}): {fallback_exc}."
                ) from fallback_exc
            usage = getattr(self.fallback, "last_usage", None)
            call = {
                "provider": self.fallback_name,
                "model": getattr(self.fallback, "model_label", self.fallback_model),
                "fallback_used": True,
                "fallback_from": self.primary_name,
                "fallback_reason": reason[:500],
            }
            self.last_usage = usage
            self.last_call = call
            self.call_history.append(dict(call))
            return result

    def fallback_summary(self) -> dict[str, Any]:
        history = list(self.call_history)
        by_provider: dict[str, int] = {}
        fallback_count = 0
        reasons: list[str] = []
        for c in history:
            p = str(c.get("provider") or "unknown")
            by_provider[p] = by_provider.get(p, 0) + 1
            if c.get("fallback_used"):
                fallback_count += 1
                r = c.get("fallback_reason")
                if r:
                    reasons.append(str(r)[:200])
        return {
            "fallback_enabled": True,
            "fallback_provider": self.fallback_name,
            "fallback_model": self.fallback_model,
            "primary_provider": self.primary_name,
            "primary_model": self.primary_model,
            "llm_calls": len(history),
            "fallback_count": fallback_count,
            "calls_by_provider": by_provider,
            "fallback_reasons": reasons,
            "call_history": history,
        }



# --------------------------------------------------------------- model chain


class ModelTimeoutError(TimeoutError):
    """مدل در زمان تعیین‌شده جواب نداد."""


class ChainExhaustedError(RuntimeError):
    """همهٔ مدل‌های زنجیره (اصلی + جایگزین‌ها) ناموفق بودند."""

    def __init__(self, attempts: list[dict[str, Any]]) -> None:
        self.attempts = attempts
        parts = [f"{a['model']}: {a.get('error') or a.get('code')}" for a in attempts]
        super().__init__("All models in the chain failed. " + " | ".join(parts)[:1500])

    @property
    def all_rate_limited(self) -> bool:
        tried = [a for a in self.attempts if a.get("code") != "skipped"]
        return bool(tried) and all(a.get("code") == "quota" for a in tried)


def _attempt_code(exc: BaseException) -> str:
    if isinstance(exc, (ModelTimeoutError, httpx.TimeoutException, TimeoutError)):
        return "timeout"
    msg = str(exc)
    m = _HTTP_STATUS_RE.search(msg)
    if m:
        code = int(m.group(1))
        if code == 429:
            return "quota"
        if code in (401, 403):
            return "auth"
        if code == 402:
            return "credit"
        if code == 404:
            return "not_found"
        if code >= 500:
            return "upstream"
        return f"http_{code}"
    low = msg.lower()
    if "valid json" in low or "json root" in low or "empty content" in low or "unexpected llm payload" in low:
        return "bad_json"
    if isinstance(exc, (httpx.TransportError, ConnectionError)):
        return "network"
    if "timed out" in low or "timeout" in low:
        return "timeout"
    return "error"


ATTEMPT_CODE_FA = {
    "timeout": "در زمان تعیین‌شده جواب نداد",
    "quota": "سهمیه/محدودیت نرخ (۴۲۹)",
    "auth": "کلید API پذیرفته نشد",
    "credit": "اعتبار کافی نیست (۴۰۲)",
    "not_found": "مدل پیدا نشد (۴۰۴)",
    "upstream": "خطای سرور مدل (5xx)",
    "bad_json": "پاسخ JSON معتبر نداد",
    "network": "خطای شبکه",
    "skipped": "به سقف کل زمان رسیدیم",
    "error": "خطا",
}


class ModelChainProvider(LLMProvider):
    """زنجیرهٔ مدل‌ها با زمان‌سنج: اول مدل اصلی؛ اگر در model_timeout ثانیه جواب نداد یا خطا داد،
    مدل جایگزین بعدی. سقف کل زمان total_timeout است.

    هیچ سوییچی بی‌صدا نیست: هر جابه‌جایی با logger.warning ثبت می‌شود و در last_call /
    call_history / fallback_events برای نمایش در خروجی و رابط کاربری می‌ماند.
    """

    def __init__(
        self,
        settings: Settings | ProviderSettingsView,
        models: list[str],
        *,
        model_timeout: float = 60.0,
        total_timeout: float = 180.0,
        temperature: float = 0.8,
        top_p: float | None = 0.95,
        fallback_on_rate_limit: bool = True,
        fallback_on_bad_json: bool = True,
        client_factory: Any = None,
        clock: Any = None,
    ) -> None:
        if not models:
            raise RuntimeError("No model configured for the chain.")
        self.settings = settings
        self.models = list(dict.fromkeys(m for m in models if m))
        self.model_timeout = float(model_timeout)
        self.total_timeout = max(float(total_timeout), float(model_timeout))
        self.temperature = float(temperature)
        self.top_p = top_p
        self.fallback_on_rate_limit = fallback_on_rate_limit
        self.fallback_on_bad_json = fallback_on_bad_json
        self._client_factory = client_factory or self._default_client
        import time as _time

        self._clock = clock or _time.monotonic
        self.last_usage: dict[str, Any] | None = None
        self.last_call: dict[str, Any] | None = None
        self.call_history: list[dict[str, Any]] = []
        self.fallback_events: list[dict[str, Any]] = []

    @property
    def provider_label(self) -> str:
        return getattr(self.settings, "provider_name", "openrouter")

    @property
    def model_label(self) -> str:
        return self.models[0]

    @property
    def last_model(self) -> str | None:
        return (self.last_call or {}).get("model")

    def _default_client(self, model: str, timeout: float) -> LLMProvider:
        return OpenAICompatibleProvider(
            self.settings,
            model_override=model,
            timeout=timeout,
            temperature=self.temperature,
            top_p=self.top_p,
            hard_deadline=True,
        )

    def _should_continue(self, code: str) -> bool:
        if code == "auth":
            return False  # همان کلید برای همهٔ مدل‌هاست؛ ادامه بی‌فایده است
        if code == "quota":
            return self.fallback_on_rate_limit
        if code == "bad_json":
            return self.fallback_on_bad_json
        return True

    def _call_with_deadline(self, client: LLMProvider, system: str, user: str, timeout: float) -> dict[str, Any]:
        """زمان‌سنج واقعی (wall-clock): حتی اگر سرور آرام‌آرام بایت بفرستد، بعد از timeout رها می‌کنیم."""
        import threading

        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["result"] = client.complete_json(system, user)
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc

        # daemon: اگر مدل رها شد، بستن برنامه منتظر این رشته نمی‌ماند
        th = threading.Thread(target=run, name="llm-chain", daemon=True)
        th.start()
        th.join(timeout)
        if th.is_alive():
            raise ModelTimeoutError(f"model did not answer within {timeout:.0f}s (timed out)")
        if "error" in box:
            raise box["error"]
        return box["result"]

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        start = self._clock()
        attempts: list[dict[str, Any]] = []
        for i, model in enumerate(self.models):
            remaining = self.total_timeout - (self._clock() - start)
            if remaining < 1:
                attempts.append({"model": model, "ok": False, "code": "skipped", "error": "total timeout reached", "seconds": 0.0})
                logger.warning("LLM chain: total timeout %.0fs reached before trying %s", self.total_timeout, model)
                break
            timeout = min(self.model_timeout, remaining)
            client = self._client_factory(model, timeout)
            t0 = self._clock()
            try:
                result = self._call_with_deadline(client, system, user, timeout)
            except Exception as exc:
                code = _attempt_code(exc)
                secs = round(self._clock() - t0, 1)
                attempts.append({"model": model, "ok": False, "code": code, "error": str(exc)[:300], "seconds": secs})
                nxt = self.models[i + 1] if i + 1 < len(self.models) else None
                if nxt and self._should_continue(code):
                    logger.warning(
                        "LLM chain: model %s failed (%s after %.1fs); falling back to %s",
                        model, code, secs, nxt,
                    )
                    self.fallback_events.append(
                        {"from": model, "to": nxt, "code": code, "seconds": secs, "timeout": timeout, "reason": str(exc)[:200]}
                    )
                    continue
                if len(self.models) == 1:
                    raise  # زنجیرهٔ تک‌مدلی: همان خطای اصلی
                raise ChainExhaustedError(attempts) from exc
            secs = round(self._clock() - t0, 1)
            attempts.append({"model": model, "ok": True, "code": "ok", "seconds": secs})
            self.last_usage = getattr(client, "last_usage", None)
            used_fallback = i > 0
            call = {
                "provider": self.provider_label,
                "model": model,
                "fallback_used": used_fallback,
                "fallback_from": self.models[0] if used_fallback else None,
                "fallback_reason": "; ".join(f"{a['model']}: {a['code']}" for a in attempts if not a["ok"]) or None,
                "attempts": attempts,
            }
            self.last_call = call
            self.call_history.append(dict(call))
            if used_fallback:
                logger.warning("LLM chain: answer came from fallback model %s (primary %s)", model, self.models[0])
            return result
        raise ChainExhaustedError(attempts)

    def fallback_summary(self) -> dict[str, Any]:
        history = list(self.call_history)
        return {
            "fallback_enabled": len(self.models) > 1,
            "models_chain": list(self.models),
            "primary_model": self.models[0],
            "llm_calls": len(history),
            "fallback_count": sum(1 for c in history if c.get("fallback_used")),
            "fallback_events": list(self.fallback_events),
            "models_used": [c.get("model") for c in history],
            "call_history": history,
        }


def describe_fallback_event_fa(ev: dict[str, Any]) -> str:
    """یک جملهٔ فارسی برای نمایش سوییچ به مدل جایگزین."""
    code = ev.get("code") or "error"
    why = ATTEMPT_CODE_FA.get(code, code)
    if code == "timeout" and ev.get("timeout"):
        why = f"در {float(ev['timeout']):.0f} ثانیه جواب نداد"
    return f"مدل «{ev.get('from')}» {why}؛ سوییچ به مدل جایگزین «{ev.get('to')}»."


def provider_call_summary(provider: LLMProvider, *, settings: Settings | None = None) -> dict[str, Any]:
    """Normalize per-run LLM visibility fields for metrics.json / UI."""
    if isinstance(provider, (FallbackLLMProvider, ModelChainProvider)):
        return provider.fallback_summary()
    history = list(getattr(provider, "call_history", []) or [])
    # If history empty but last_call exists, include it
    last = getattr(provider, "last_call", None)
    if not history and isinstance(last, dict):
        history = [dict(last)]
    by_provider: dict[str, int] = {}
    for c in history:
        p = str(c.get("provider") or "unknown")
        by_provider[p] = by_provider.get(p, 0) + 1
    primary = None
    model = None
    if settings is not None:
        primary = settings.provider_name
        try:
            model = settings.model
        except RuntimeError:
            model = None
    if primary is None and history:
        primary = history[0].get("provider")
        model = history[0].get("model")
    return {
        "fallback_enabled": False,
        "fallback_provider": None,
        "fallback_model": None,
        "primary_provider": primary,
        "primary_model": model,
        "llm_calls": len(history),
        "fallback_count": 0,
        "calls_by_provider": by_provider,
        "fallback_reasons": [],
        "call_history": history,
    }


def get_provider(
    settings: Settings | None = None,
    *,
    provider_override: str | None = None,
    model_override: str | None = None,
) -> LLMProvider:
    """
    Build the LLM client for one run.

    ``provider_override`` / ``model_override`` select primary for this call only
    (CLI flags / web UI). Fallback still comes from LLM_FALLBACK_PROVIDER when
    set and different from the chosen primary. Model override applies to primary;
    fallback keeps its own env model unless the same override is intentional —
    we only override primary so switching OpenRouter→Gemini with a Gemini model
    id does not break the fallback chain.
    """
    from darsamooz.config import normalize_provider_id

    settings = settings or get_settings()
    primary_name = normalize_provider_id(provider_override) or settings.provider_name
    primary_view = ProviderSettingsView(
        settings, primary_name, model_override=model_override
    )
    if not primary_view.api_key:
        raise RuntimeError(
            f"No API key configured for provider {primary_name!r}. "
            "Set the matching *_API_KEY in .env."
        )
    try:
        _ = primary_view.model
    except RuntimeError as exc:
        raise RuntimeError(
            f"Model missing for provider {primary_name!r}: {exc}. "
            "Pass --model / UI model, or set the matching *_MODEL in .env."
        ) from exc

    primary = OpenAICompatibleProvider(primary_view, model_override=model_override)

    fb_name = settings.fallback_provider_name
    if not fb_name or fb_name == primary_name:
        return primary

    # Fallback uses its own env model (not the primary model override).
    fb_view = ProviderSettingsView(settings, fb_name, model_override=None)
    if not fb_view.api_key:
        raise RuntimeError(
            f"LLM_FALLBACK_PROVIDER={fb_name!r} is set but no API key is configured "
            f"for that provider. Set the matching *_API_KEY or clear LLM_FALLBACK_PROVIDER."
        )
    try:
        fb_model = fb_view.model
    except RuntimeError as exc:
        raise RuntimeError(
            f"LLM_FALLBACK_PROVIDER={fb_name!r} is set but its model env is missing: {exc}"
        ) from exc

    fallback = OpenAICompatibleProvider(fb_view, model_override=None)
    return FallbackLLMProvider(
        primary,
        fallback,
        primary_name=primary_name,
        primary_model=primary.model_label,
        fallback_name=fb_name,
        fallback_model=fb_model,
    )
