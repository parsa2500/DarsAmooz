"""تنظیمات مشترک تست‌ها.

- بانک سؤال در تست‌ها همیشه به یک فایل موقت می‌رود تا data/question_bank.db واقعی دست نخورد.
- تست‌های قدیمی ایجنت‌های یابنده با FINDER_AGENTS_ENABLED=true اجرا می‌شوند (رفتار قبلی).
  تست‌های علامت‌خورده با @pytest.mark.finder_disabled با پیش‌فرض جدید (خاموش) اجرا می‌شوند.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_question_bank(tmp_path, monkeypatch):
    monkeypatch.setenv("QUESTION_BANK_PATH", str(tmp_path / "question_bank.db"))
    # تنظیمات صفحهٔ /settings هم در تست‌ها به فایل موقت می‌رود تا data/settings.json واقعی اثر نگذارد
    monkeypatch.setenv("DARSAMOOZ_SETTINGS_PATH", str(tmp_path / "settings.json"))


@pytest.fixture(autouse=True)
def _finder_flag(request, monkeypatch):
    if request.node.get_closest_marker("finder_disabled"):
        monkeypatch.delenv("FINDER_AGENTS_ENABLED", raising=False)
    else:
        monkeypatch.setenv("FINDER_AGENTS_ENABLED", "true")


def pytest_configure(config):
    config.addinivalue_line("markers", "finder_disabled: run with finder agents off (project default)")
