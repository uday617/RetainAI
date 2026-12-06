import logging
import smtplib
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auth import Membership, User
from app.models.business import Notification, NotificationPreference
from app.services.email import EmailNotConfigured, send_email

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NotificationEmail:
    user_id: uuid.UUID
    notification_type: str
    recipient: str
    subject: str
    body: str


def add_member_notifications(
    db: Session,
    organization_id: uuid.UUID,
    notification_type: str,
    title: str,
    body: str,
) -> list[NotificationEmail]:
    preference_rows = db.scalars(
        select(NotificationPreference).where(NotificationPreference.organization_id == organization_id)
    ).all()
    preferences = {row.user_id: row.preferences for row in preference_rows}
    members = db.execute(
        select(Membership.user_id, User.email)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == organization_id, User.is_active.is_(True))
    ).all()

    emails = []
    for user_id, email in members:
        user_preferences = preferences.get(user_id, {})
        if not user_preferences.get(notification_type, True):
            continue
        db.add(Notification(
            organization_id=organization_id,
            user_id=user_id,
            notification_type=notification_type,
            title=title,
            body=body,
        ))
        if user_preferences.get("email_alerts", False):
            emails.append(NotificationEmail(
                user_id=user_id,
                notification_type=notification_type,
                recipient=email,
                subject=f"RetainAI: {title}",
                body=body,
            ))
    return emails


def send_notification_emails(emails: list[NotificationEmail]) -> None:
    for email in emails:
        try:
            send_email(email.recipient, email.subject, email.body)
        except EmailNotConfigured:
            logger.warning(
                "Email alert for user %s (%s) was not sent because SMTP is not configured",
                email.user_id,
                email.notification_type,
            )
        except (OSError, smtplib.SMTPException):
            logger.exception(
                "Email alert delivery failed for user %s (%s)",
                email.user_id,
                email.notification_type,
            )
