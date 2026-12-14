"""کلید روشن/خاموش ایجنت‌های یابنده (جستجوی وب، تشخیص موضوع، بستهٔ الگو، الگوبرداری وب).

پیش‌فرض: خاموش. برای روشن کردن دوباره: FINDER_AGENTS_ENABLED=true در .env
کد ایجنت‌ها پاک نشده و با همین کلید برمی‌گردد.
"""

from __future__ import annotations

import os

FINDER_DISABLED_NOTICE_FA = (
    "ایجنت‌های یابنده (جستجوی وب، تشخیص موضوع و بستهٔ الگو) فعلاً خاموش‌اند؛ "
    "سؤال‌ها فقط توسط هوش مصنوعی و از روی متن سند ساخته می‌شوند. "
    "برای روشن کردن دوباره FINDER_AGENTS_ENABLED=true را در .env بگذارید."
)

_TRUE = {"1", "true", "yes", "on", "enable", "enabled"}


def finder_agents_enabled() -> bool:
    """data/settings.json (صفحهٔ /settings) اگر مقدار داشته باشد، وگرنه FINDER_AGENTS_ENABLED در .env."""
    try:
        from darsamooz.app_settings import read_overrides

        over = read_overrides()
        if "finder_agents_enabled" in over:
            return bool(over["finder_agents_enabled"])
    except Exception:  # noqa: BLE001
        pass
    raw = (os.environ.get("FINDER_AGENTS_ENABLED") or "").strip().lower()
    return raw in _TRUE


class FinderDisabledError(RuntimeError):
    """ایجنت یابنده خاموش است."""

    def __init__(self) -> None:
        super().__init__(FINDER_DISABLED_NOTICE_FA)


def require_finder_agents() -> None:
    if not finder_agents_enabled():
        raise FinderDisabledError()
