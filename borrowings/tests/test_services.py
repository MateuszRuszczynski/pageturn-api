from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError

from books.models import Book
from borrowings import notifications, services
from borrowings.models import Borrowing
from borrowings.tasks import (
    check_overdue_borrowings,
    send_telegram_notification_task,
)
from payments.models import Payment

STRIPE = "borrowings.services.create_stripe_checkout_session"
TASK = "borrowings.services.send_telegram_notification_task"
STRIPE_OK = {"session_url": "https://stripe.test/s", "session_id": "cs_1"}


class BaseServiceTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="u@library.com", password="Password123!"
        )
        self.book = Book.objects.create(
            title="Dune",
            author="Frank Herbert",
            cover="SOFT",
            inventory=1,
            daily_fee=Decimal("3.50"),
        )
        self.due = date.today() + timedelta(days=5)


class BorrowBookTests(BaseServiceTest):
    @patch(TASK)
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_borrow_reserves_copy_and_creates_payment(self, stripe, task):
        with self.captureOnCommitCallbacks(execute=True):
            borrowing = services.borrow_book(self.user, self.book, self.due)

        self.book.refresh_from_db()
        self.assertEqual(self.book.inventory, 0)
        payment = borrowing.payments.get()
        self.assertEqual(payment.session_id, "cs_1")
        self.assertEqual(payment.money_to_pay, Decimal("17.50"))
        task.delay.assert_called_once()

    @patch(TASK)
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_out_of_stock_is_rejected(self, stripe, task):
        Book.objects.filter(pk=self.book.pk).update(inventory=0)

        with self.assertRaises(ValidationError):
            services.borrow_book(self.user, self.book, self.due)

        self.assertFalse(Borrowing.objects.exists())
        stripe.assert_not_called()
        task.delay.assert_not_called()

    @patch(TASK)
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_stale_book_instance_does_not_bypass_stock_check(
        self, stripe, task
    ):
        Book.objects.filter(pk=self.book.pk).update(inventory=0)
        self.assertEqual(self.book.inventory, 1)

        with self.assertRaises(ValidationError):
            services.borrow_book(self.user, self.book, self.due)

    @patch(TASK)
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_stale_book_instance_does_not_overwrite_inventory(
        self, stripe, task
    ):
        Book.objects.filter(pk=self.book.pk).update(inventory=3)

        services.borrow_book(self.user, self.book, self.due)

        self.assertEqual(Book.objects.get(pk=self.book.pk).inventory, 2)

    @patch(TASK)
    @patch(STRIPE, return_value={})
    def test_stripe_failure_rolls_back_and_sends_no_notification(
        self, stripe, task
    ):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(ValidationError):
                services.borrow_book(self.user, self.book, self.due)

        self.book.refresh_from_db()
        self.assertEqual(self.book.inventory, 1)
        self.assertFalse(Borrowing.objects.exists())
        self.assertFalse(Payment.objects.exists())
        task.delay.assert_not_called()

    @patch(TASK)
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_free_book_creates_no_payment(self, stripe, task):
        Book.objects.filter(pk=self.book.pk).update(daily_fee=0)
        self.book.refresh_from_db()

        borrowing = services.borrow_book(self.user, self.book, self.due)

        self.assertFalse(borrowing.payments.exists())
        stripe.assert_not_called()


class ReturnBookTests(BaseServiceTest):
    def _overdue_borrowing(self, days_late):
        borrowing = Borrowing.objects.create(
            user=self.user, book=self.book, expected_return_date=self.due
        )
        Borrowing.objects.filter(pk=borrowing.pk).update(
            borrow_date=date.today() - timedelta(days=days_late + 5),
            expected_return_date=date.today() - timedelta(days=days_late),
        )
        borrowing.refresh_from_db()
        return borrowing

    @patch(STRIPE, return_value=STRIPE_OK)
    def test_fine_gets_stripe_session(self, stripe):
        borrowing = self._overdue_borrowing(days_late=4)

        services.return_book(borrowing)

        fine = Payment.objects.get(type=Payment.TypeChoices.FINE)
        self.assertEqual(fine.money_to_pay, Decimal("28.00"))
        self.assertEqual(fine.session_url, STRIPE_OK["session_url"])
        self.assertEqual(fine.session_id, "cs_1")

    @override_settings(FINE_MULTIPLIER=Decimal("3"))
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_fine_multiplier_comes_from_settings(self, stripe):
        borrowing = self._overdue_borrowing(days_late=2)

        services.return_book(borrowing)

        fine = Payment.objects.get(type=Payment.TypeChoices.FINE)
        self.assertEqual(fine.money_to_pay, Decimal("21.00"))

    @patch(STRIPE, return_value=STRIPE_OK)
    def test_large_fine_fits_in_money_field(self, stripe):
        borrowing = self._overdue_borrowing(days_late=200)

        services.return_book(borrowing)

        fine = Payment.objects.get(type=Payment.TypeChoices.FINE)
        self.assertEqual(fine.money_to_pay, Decimal("1400.00"))

    @patch(STRIPE, return_value={})
    def test_stripe_failure_does_not_undo_the_return(self, stripe):
        borrowing = self._overdue_borrowing(days_late=1)

        services.return_book(borrowing)

        borrowing.refresh_from_db()
        self.book.refresh_from_db()
        self.assertEqual(borrowing.actual_return_date, date.today())
        self.assertEqual(self.book.inventory, 2)
        self.assertTrue(Payment.objects.filter(session_id=None).exists())

    @patch(STRIPE, return_value=STRIPE_OK)
    def test_second_return_is_rejected(self, stripe):
        borrowing = self._overdue_borrowing(days_late=1)
        services.return_book(borrowing)

        with self.assertRaises(services.BorrowingAlreadyReturned):
            services.return_book(borrowing)

        self.book.refresh_from_db()
        self.assertEqual(self.book.inventory, 2)


class PaymentConstraintTests(BaseServiceTest):
    def test_money_to_pay_must_be_positive(self):
        borrowing = Borrowing.objects.create(
            user=self.user, book=self.book, expected_return_date=self.due
        )
        with self.assertRaises(IntegrityError):
            Payment.objects.create(
                type=Payment.TypeChoices.FINE,
                borrowing=borrowing,
                money_to_pay=Decimal("0"),
            )


class OverdueTaskTests(BaseServiceTest):
    @patch("borrowings.tasks.send_telegram_notification")
    def test_report_header_appears_once(self, notify):
        for i in range(3):
            book = Book.objects.create(
                title=f"B{i}",
                author="A",
                cover="HARD",
                inventory=1,
                daily_fee=Decimal("1.00"),
            )
            b = Borrowing.objects.create(
                user=self.user, book=book, expected_return_date=self.due
            )
            Borrowing.objects.filter(pk=b.pk).update(
                borrow_date=date.today() - timedelta(days=9),
                expected_return_date=date.today() - timedelta(days=2),
            )

        check_overdue_borrowings()

        message = notify.call_args.args[0]
        self.assertEqual(message.count("OVERDUE BORROWINGS ALERT"), 1)
        self.assertEqual(message.count("*User:*"), 3)

    @patch("borrowings.tasks.send_telegram_notification")
    def test_no_overdue_sends_all_clear(self, notify):
        check_overdue_borrowings()

        notify.assert_called_once()
        self.assertIn("No overdue borrowings", notify.call_args.args[0])

    @patch("borrowings.tasks.send_telegram_notification")
    def test_notification_task_delegates_message(self, notify):
        send_telegram_notification_task("hello")

        notify.assert_called_once_with("hello")


class TelegramNotificationTests(TestCase):
    @patch.dict(
        "os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}
    )
    @patch("borrowings.notifications.requests.post")
    def test_skipped_without_credentials(self, post):
        notifications.send_telegram_notification("hi")

        post.assert_not_called()

    @patch.dict(
        "os.environ", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
    )
    @patch("borrowings.notifications.requests.post")
    def test_posts_message_to_telegram(self, post):
        notifications.send_telegram_notification("hi")

        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs["json"]["text"], "hi")

    @patch.dict(
        "os.environ", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
    )
    @patch("borrowings.notifications.requests.post")
    def test_request_errors_are_swallowed(self, post):
        post.side_effect = notifications.requests.ConnectionError("down")

        notifications.send_telegram_notification("hi")
