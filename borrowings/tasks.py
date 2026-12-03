from html import escape

from celery import shared_task
from django.utils import timezone

from borrowings.models import Borrowing
from borrowings.notifications import (
    TelegramNotificationError,
    send_telegram_notification,
)

TELEGRAM_MESSAGE_LIMIT = 4096


def split_report(header: str, entries: list[str]) -> list[str]:
    messages = []
    current = header
    for entry in entries:
        if len(current) + len(entry) > TELEGRAM_MESSAGE_LIMIT:
            messages.append(current)
            current = ""
        current += entry
    messages.append(current)
    return messages


@shared_task(
    autoretry_for=(TelegramNotificationError,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
)
def send_telegram_notification_task(message: str) -> None:
    send_telegram_notification(message)


@shared_task
def check_overdue_borrowings():
    today = timezone.localdate()
    overdue_list = Borrowing.objects.filter(
        expected_return_date__lt=today, actual_return_date__isnull=True
    ).select_related("user", "book")

    if not overdue_list.exists():
        send_telegram_notification_task.delay(
            "🔍 <b>Library Audit:</b> No overdue borrowings detected today!"
        )
        return

    header = (
        f"⚠️ <b>OVERDUE BORROWINGS ALERT ({today})</b>\n"
        f"The following users have exceeded their return deadlines:\n"
    )
    entries = []
    for borrowing in overdue_list:
        overdue_days = (today - borrowing.expected_return_date).days

        entries.append(
            f"\n👤 <b>User:</b> {escape(borrowing.user.email)}\n"
            f"📖 <b>Book:</b> <i>{escape(borrowing.book.title)}</i>\n"
            f"📅 <b>Deadline was:</b> {borrowing.expected_return_date}\n"
            f"🚨 <b>Overdue by:</b> <code>{overdue_days} days</code>\n"
        )

    for message in split_report(header, entries):
        send_telegram_notification_task.delay(message)
