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
    raw = (os.environ.get("FINDER_AGENTS_ENABLED") or "").strip().lower()
    return raw in _TRUE


class FinderDisabledError(RuntimeError):
    """ایجنت یابنده خاموش است."""

    def __init__(self) -> None:
        super().__init__(FINDER_DISABLED_NOTICE_FA)


def require_finder_agents() -> None:
    if not finder_agents_enabled():
        raise FinderDisabledError()
