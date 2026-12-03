from datetime import date

from celery import shared_task

from borrowings.models import Borrowing
from borrowings.notifications import send_telegram_notification


@shared_task
def send_telegram_notification_task(message: str) -> None:
    send_telegram_notification(message)


@shared_task
def check_overdue_borrowings():
    overdue_list = Borrowing.objects.filter(
        expected_return_date__lt=date.today(), actual_return_date__isnull=True
    ).select_related("user", "book")

    if not overdue_list.exists():
        send_telegram_notification(
            "🔍 *Library Audit:* No overdue borrowings detected today!"
        )
        return

    body = (
        f"⚠️ *OVERDUE BORROWINGS ALERT ({date.today()})*\n"
        f"The following users have exceeded their return deadlines:\n"
    )
    for borrowing in overdue_list:
        overdue_days = (date.today() - borrowing.expected_return_date).days

        body += (
            f"\n👤 *User:* {borrowing.user.email}\n"
            f"📖 *Book:* _{borrowing.book.title}_\n"
            f"📅 *Deadline was:* {borrowing.expected_return_date}\n"
            f"🚨 *Overdue by:* `{overdue_days} days`\n"
        )

    send_telegram_notification(body)
