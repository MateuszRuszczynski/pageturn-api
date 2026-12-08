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
    TELEGRAM_MESSAGE_LIMIT,
    check_overdue_borrowings,
    send_telegram_notification_task,
    split_report,
)
from payments.exceptions import PaymentGatewayError
from payments.models import Payment

STRIPE = "borrowings.services.create_stripe_checkout_session"
TASK = "borrowings.services.send_telegram_notification_task"
STRIPE_OK = {"session_url": "https://stripe.test/s", "session_id": "cs_1"}


def unique_session(payment, request):
    return {**STRIPE_OK, "session_id": f"cs_{payment.pk}"}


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
            with self.assertRaises(PaymentGatewayError):
                services.borrow_book(self.user, self.book, self.due)

        self.book.refresh_from_db()
        self.assertEqual(self.book.inventory, 1)
        self.assertFalse(Borrowing.objects.exists())
        self.assertFalse(Payment.objects.exists())
        task.delay.assert_not_called()

    @patch(TASK)
    def test_return_during_stripe_call_does_not_inflate_stock(self, task):
        def returned_meanwhile(payment, request):
            services.return_book(payment.borrowing)
            return {}

        with patch(STRIPE, side_effect=returned_meanwhile):
            with self.assertRaises(PaymentGatewayError):
                services.borrow_book(self.user, self.book, self.due)

        self.book.refresh_from_db()
        self.assertEqual(self.book.inventory, 1)
        self.assertFalse(Borrowing.objects.exists())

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

    @patch(STRIPE, return_value={})
    def test_return_date_comes_from_local_date(self, stripe):
        borrowing = self._overdue_borrowing(days_late=1)
        returned_on = date.today() + timedelta(days=1)

        with patch(
            "borrowings.services.timezone.localdate",
            return_value=returned_on,
        ):
            result = services.return_book(borrowing)

        self.assertEqual(result.actual_return_date, returned_on)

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
    @patch("borrowings.tasks.send_telegram_notification_task")
    def test_report_header_appears_once(self, task):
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

        message = task.delay.call_args.args[0]
        self.assertEqual(message.count("OVERDUE BORROWINGS ALERT"), 1)
        self.assertEqual(message.count("<b>User:</b>"), 3)

    def test_split_report_keeps_short_report_in_one_message(self):
        self.assertEqual(split_report("H\n", ["a", "b"]), ["H\nab"])

    def test_split_report_respects_message_limit(self):
        entries = ["x" * 1000 for _ in range(10)]

        messages = split_report("H\n", entries)

        self.assertGreater(len(messages), 1)
        self.assertTrue(
            all(len(m) <= TELEGRAM_MESSAGE_LIMIT for m in messages)
        )
        self.assertEqual("".join(messages), "H\n" + "".join(entries))

    @patch("borrowings.tasks.send_telegram_notification_task")
    def test_large_report_is_sent_in_several_messages(self, task):
        for i in range(60):
            user = get_user_model().objects.create_user(
                email=f"{'u' * 60}{i}@example.com", password="Password123!"
            )
            book = Book.objects.create(
                title="T" * 100,
                author="A",
                cover="HARD",
                inventory=1,
                daily_fee=Decimal("1.00"),
            )
            b = Borrowing.objects.create(
                user=user, book=book, expected_return_date=self.due
            )
            Borrowing.objects.filter(pk=b.pk).update(
                borrow_date=date.today() - timedelta(days=9),
                expected_return_date=date.today() - timedelta(days=2),
            )

        check_overdue_borrowings()

        messages = [call.args[0] for call in task.delay.call_args_list]
        self.assertGreater(len(messages), 1)
        self.assertTrue(
            all(len(m) <= TELEGRAM_MESSAGE_LIMIT for m in messages)
        )
        self.assertEqual(
            sum(m.count("OVERDUE BORROWINGS ALERT") for m in messages), 1
        )

    @patch("borrowings.tasks.send_telegram_notification_task")
    def test_report_escapes_user_data(self, task):
        user = get_user_model().objects.create_user(
            email="a_b<i>@example.com", password="StrongPass123!"
        )
        book = Book.objects.create(
            title="R&D <b>",
            author="A",
            cover="HARD",
            inventory=1,
            daily_fee=Decimal("1.00"),
        )
        b = Borrowing.objects.create(
            user=user, book=book, expected_return_date=self.due
        )
        Borrowing.objects.filter(pk=b.pk).update(
            borrow_date=date.today() - timedelta(days=9),
            expected_return_date=date.today() - timedelta(days=2),
        )

        check_overdue_borrowings()

        message = task.delay.call_args.args[0]
        self.assertIn("a_b&lt;i&gt;@example.com", message)
        self.assertIn("R&amp;D &lt;b&gt;", message)

    @patch("borrowings.tasks.send_telegram_notification_task")
    def test_no_overdue_sends_all_clear(self, task):
        check_overdue_borrowings()

        task.delay.assert_called_once()
        self.assertIn("No overdue borrowings", task.delay.call_args.args[0])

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
    def test_network_errors_raise_without_leaking_token(self, post):
        post.side_effect = notifications.requests.ConnectionError(
            "https://api.telegram.org/bott/sendMessage"
        )

        with self.assertRaises(notifications.TelegramNotificationError) as ctx:
            notifications.send_telegram_notification("hi")

        self.assertNotIn("bott", str(ctx.exception))

    @patch.dict(
        "os.environ", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
    )
    @patch("borrowings.notifications.requests.post")
    def test_server_errors_are_retryable(self, post):
        post.return_value.ok = False
        post.return_value.status_code = 502

        with self.assertRaises(notifications.TelegramNotificationError):
            notifications.send_telegram_notification("hi")

    @patch.dict(
        "os.environ", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
    )
    @patch("borrowings.notifications.requests.post")
    def test_client_errors_are_not_retried(self, post):
        post.return_value.ok = False
        post.return_value.status_code = 400

        notifications.send_telegram_notification("hi")

    @patch.dict(
        "os.environ", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
    )
    @patch("borrowings.notifications.requests.post")
    def test_message_is_sent_as_html(self, post):
        notifications.send_telegram_notification("hi")

        self.assertEqual(post.call_args.kwargs["json"]["parse_mode"], "HTML")


class UnsettledPaymentsBorrowTests(BaseServiceTest):
    @patch(TASK)
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_pending_payment_blocks_new_borrowing(self, stripe, task):
        old = Borrowing.objects.create(
            user=self.user, book=self.book, expected_return_date=self.due
        )
        Payment.objects.create(
            type=Payment.TypeChoices.PAYMENT,
            borrowing=old,
            money_to_pay=Decimal("5.00"),
        )

        with self.assertRaises(ValidationError):
            services.borrow_book(self.user, self.book, self.due)

        self.assertEqual(Borrowing.objects.count(), 1)
        stripe.assert_not_called()

    @patch(TASK)
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_expired_payment_blocks_new_borrowing(self, stripe, task):
        old = Borrowing.objects.create(
            user=self.user,
            book=self.book,
            expected_return_date=self.due,
            actual_return_date=date.today(),
        )
        Payment.objects.create(
            status=Payment.StatusChoices.EXPIRED,
            type=Payment.TypeChoices.PAYMENT,
            borrowing=old,
            money_to_pay=Decimal("5.00"),
        )

        with self.assertRaises(ValidationError):
            services.borrow_book(self.user, self.book, self.due)

        self.assertEqual(Borrowing.objects.count(), 1)
        stripe.assert_not_called()

    @patch(TASK)
    @patch(STRIPE, return_value={**STRIPE_OK, "expires_at": None})
    def test_session_data_is_stored_on_payment(self, stripe, task):
        borrowing = services.borrow_book(self.user, self.book, self.due)

        payment = borrowing.payments.get()
        self.assertEqual(payment.session_id, "cs_1")


class DuplicateBorrowingTests(BaseServiceTest):
    @patch(TASK)
    @patch(STRIPE, return_value=STRIPE_OK)
    def test_same_book_cannot_be_borrowed_twice_at_once(self, stripe, task):
        self.book.inventory = 5
        self.book.save()
        services.borrow_book(self.user, self.book, self.due)
        Payment.objects.update(status=Payment.StatusChoices.PAID)

        with self.assertRaises(ValidationError) as ctx:
            services.borrow_book(self.user, self.book, self.due)

        self.assertIn("book", ctx.exception.detail)
        self.book.refresh_from_db()
        self.assertEqual(self.book.inventory, 4)
        self.assertEqual(Borrowing.objects.count(), 1)

    @patch(TASK)
    @patch(STRIPE, side_effect=unique_session)
    def test_book_can_be_borrowed_again_after_return(self, stripe, task):
        self.book.inventory = 5
        self.book.save()
        first = services.borrow_book(self.user, self.book, self.due)
        Payment.objects.update(status=Payment.StatusChoices.PAID)
        services.return_book(first)

        second = services.borrow_book(self.user, self.book, self.due)

        self.assertNotEqual(first.pk, second.pk)

    @patch(TASK)
    @patch(STRIPE, side_effect=unique_session)
    def test_another_user_can_borrow_the_same_book(self, stripe, task):
        self.book.inventory = 5
        self.book.save()
        other = get_user_model().objects.create_user(
            email="other@library.com", password="Password123!"
        )
        services.borrow_book(self.user, self.book, self.due)

        borrowing = services.borrow_book(other, self.book, self.due)

        self.assertEqual(borrowing.user, other)

    def test_database_rejects_duplicate_active_borrowing(self):
        Borrowing.objects.create(
            user=self.user, book=self.book, expected_return_date=self.due
        )

        with self.assertRaises(IntegrityError):
            Borrowing.objects.create(
                user=self.user, book=self.book, expected_return_date=self.due
            )
