"""Текст сообщения бота уведомлений — без сети."""
from datetime import datetime, timezone

from serpin_tg import notify


def test_message_text(monkeypatch):
    monkeypatch.setattr(notify.settings, "SITE_URL", "https://serpin.example/")
    r = {"id": 7, "severity": "critical", "title": "«Команда Альфа KZ»: признаки финансовой пирамиды выявлены",
         "body": "Признаки S1, S3 <script>", "target_type": "channel", "target_id": 1,
         "created_at": datetime(2026, 11, 20, 6, 0, tzinfo=timezone.utc)}
    t = notify.message(r, "Команда Альфа KZ")
    assert t.startswith("🔴 <b>СРОЧНО</b>") and "&lt;script&gt;" in t and "Чат: Команда Альфа KZ" in t
    assert "20.11.2026 11:00 (Астана)" in t and 'href="https://serpin.example/#alerts/7"' in t
    assert "Автоматический вывод" in t


def test_not_configured_sends_nothing(monkeypatch):
    monkeypatch.setattr(notify.settings, "NOTIFY_BOT_TOKEN", "")
    assert notify.run() == 0 and not notify.configured()
