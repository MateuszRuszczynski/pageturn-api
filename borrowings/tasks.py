from datetime import date
from html import escape

from celery import shared_task

from borrowings.models import Borrowing
from borrowings.notifications import (
    TelegramNotificationError,
    send_telegram_notification,
)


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
    overdue_list = Borrowing.objects.filter(
        expected_return_date__lt=date.today(), actual_return_date__isnull=True
    ).select_related("user", "book")

    if not overdue_list.exists():
        send_telegram_notification_task.delay(
            "🔍 <b>Library Audit:</b> No overdue borrowings detected today!"
        )
        return

    body = (
        f"⚠️ <b>OVERDUE BORROWINGS ALERT ({date.today()})</b>\n"
        f"The following users have exceeded their return deadlines:\n"
    )
    for borrowing in overdue_list:
        overdue_days = (date.today() - borrowing.expected_return_date).days

        body += (
            f"\n👤 <b>User:</b> {escape(borrowing.user.email)}\n"
            f"📖 <b>Book:</b> <i>{escape(borrowing.book.title)}</i>\n"
            f"📅 <b>Deadline was:</b> {borrowing.expected_return_date}\n"
            f"🚨 <b>Overdue by:</b> <code>{overdue_days} days</code>\n"
        )

    send_telegram_notification_task.delay(body)
