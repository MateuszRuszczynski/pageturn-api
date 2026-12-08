import logging
from datetime import date
from decimal import Decimal
from html import escape

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from books.models import Book
from borrowings.models import Borrowing
from borrowings.tasks import send_telegram_notification_task
from payments.exceptions import PaymentGatewayError
from payments.models import Payment
from payments.services import (
    create_stripe_checkout_session,
    has_unsettled_payments,
)

logger = logging.getLogger(__name__)


class BorrowingAlreadyReturned(Exception):
    pass


def calculate_rental_price(borrowing: Borrowing) -> Decimal:
    days = (borrowing.expected_return_date - borrowing.borrow_date).days
    return Decimal(max(days, 1)) * borrowing.book.daily_fee


def calculate_fine(borrowing: Borrowing, returned_on: date) -> Decimal:
    overdue_days = (returned_on - borrowing.expected_return_date).days
    if overdue_days <= 0:
        return Decimal("0")
    return (
        Decimal(overdue_days)
        * borrowing.book.daily_fee
        * settings.FINE_MULTIPLIER
    )


def _attach_stripe_session(payment: Payment, request) -> bool:
    stripe_data = create_stripe_checkout_session(payment, request)
    if not stripe_data:
        return False

    payment.session_url = stripe_data.get("session_url")
    payment.session_id = stripe_data.get("session_id")
    payment.expires_at = stripe_data.get("expires_at")
    payment.save(update_fields=["session_url", "session_id", "expires_at"])
    return True


def _cancel_borrowing(borrowing: Borrowing) -> None:
    with transaction.atomic():
        locked = Borrowing.objects.select_for_update().get(pk=borrowing.pk)
        if locked.actual_return_date is None:
            Book.objects.filter(pk=locked.book_id).update(
                inventory=F("inventory") + 1
            )
        locked.delete()


def _notify_on_commit(message: str) -> None:
    def _send():
        try:
            send_telegram_notification_task.delay(message)
        except Exception:
            logger.exception("Could not enqueue Telegram notification.")

    transaction.on_commit(_send)


def borrow_book(user, book: Book, expected_return_date: date, request=None):
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=user.pk)
        if has_unsettled_payments(user):
            raise ValidationError(
                {
                    "non_field_errors": [
                        "You cannot borrow new books because you have "
                        "unpaid payments or fines. "
                        "Please settle your pending balances first."
                    ]
                }
            )

        if Borrowing.objects.filter(
            user=user, book=book, actual_return_date__isnull=True
        ).exists():
            raise ValidationError(
                {"book": "You have already borrowed this book."}
            )

        locked_book = Book.objects.select_for_update().get(pk=book.pk)
        if locked_book.inventory <= 0:
            raise ValidationError(
                {"book": f"Sorry, '{locked_book.title}' is out of stock."}
            )

        Book.objects.filter(pk=locked_book.pk).update(
            inventory=F("inventory") - 1
        )
        borrowing = Borrowing.objects.create(
            user=user,
            book=locked_book,
            expected_return_date=expected_return_date,
        )

        total_price = calculate_rental_price(borrowing)
        payment = None
        if total_price > 0:
            payment = Payment.objects.create(
                status=Payment.StatusChoices.PENDING,
                type=Payment.TypeChoices.PAYMENT,
                borrowing=borrowing,
                money_to_pay=total_price,
            )

    if payment is not None and not _attach_stripe_session(payment, request):
        _cancel_borrowing(borrowing)
        raise PaymentGatewayError

    _notify_on_commit(
        f"🚀 <b>New Borrowing Created!</b>\n\n"
        f"• <b>User ID:</b> {user.id}\n"
        f"• <b>Book:</b> '{escape(locked_book.title)}' "
        f"by {escape(locked_book.author)}\n"
        f"• <b>Expected Return:</b> {borrowing.expected_return_date}"
    )
    return borrowing


def return_book(borrowing: Borrowing, request=None) -> Borrowing:
    today = timezone.localdate()
    fine_payment = None

    with transaction.atomic():
        locked = Borrowing.objects.select_for_update(of=("self",)).get(
            pk=borrowing.pk
        )
        if locked.actual_return_date is not None:
            raise BorrowingAlreadyReturned

        book = Book.objects.select_for_update().get(pk=locked.book_id)
        locked.actual_return_date = today
        locked.save(update_fields=["actual_return_date"])
        Book.objects.filter(pk=book.pk).update(inventory=F("inventory") + 1)

        locked.book = book
        fine_amount = calculate_fine(locked, today)
        if fine_amount > 0:
            fine_payment = Payment.objects.create(
                status=Payment.StatusChoices.PENDING,
                type=Payment.TypeChoices.FINE,
                borrowing=locked,
                money_to_pay=fine_amount,
            )

    if fine_payment is not None and not _attach_stripe_session(
        fine_payment, request
    ):
        logger.error(
            "Stripe session for fine payment %s was not created.",
            fine_payment.pk,
        )

    return Borrowing.objects.select_related("book", "user").get(pk=locked.pk)
