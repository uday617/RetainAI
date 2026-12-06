import logging
import uuid

from app.services.email import EmailNotConfigured
from app.services.notification_delivery import NotificationEmail, send_notification_emails


def test_missing_smtp_is_logged_without_failing_the_business_action(monkeypatch, caplog):
    def fail_sending(*_args):
        raise EmailNotConfigured("SMTP is not configured")

    monkeypatch.setattr("app.services.notification_delivery.send_email", fail_sending)
    email = NotificationEmail(
        user_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        notification_type="prediction_completed",
        recipient="member@example.com",
        subject="RetainAI: Prediction completed",
        body="Prediction run complete.",
    )
    with caplog.at_level(logging.WARNING, logger="app.services.notification_delivery"):
        send_notification_emails([email])
    assert "SMTP is not configured" in caplog.text
