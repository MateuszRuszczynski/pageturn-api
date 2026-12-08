from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from books.models import Book
from borrowings.models import Borrowing
from payments.models import Payment


class PaymentTestBase(APITestCase):
    def setUp(self):
        self.client = APIClient()

        self.admin_user = get_user_model().objects.create_superuser(
            email="admin@library.com", password="AdminPassword123!"
        )
        self.user1 = get_user_model().objects.create_user(
            email="user1@library.com", password="User1Password123!"
        )
        self.user2 = get_user_model().objects.create_user(
            email="user2@library.com", password="User2Password123!"
        )

        self.book = Book.objects.create(
            title="Test Book",
            author="Author",
            cover="HARD",
            inventory=5,
            daily_fee=Decimal("2.50"),
        )

        self.borrowing1 = Borrowing.objects.create(
            book=self.book,
            user=self.user1,
            expected_return_date=date.today() + timedelta(days=10),
        )
        self.borrowing2 = Borrowing.objects.create(
            book=self.book,
            user=self.user2,
            expected_return_date=date.today() + timedelta(days=10),
        )

        self.payment_user1 = Payment.objects.create(
            status=Payment.StatusChoices.PENDING,
            type=Payment.TypeChoices.PAYMENT,
            borrowing=self.borrowing1,
            session_url="https://checkout.stripe.com/pay/session_1",
            session_id="cs_test_1",
            money_to_pay=Decimal("12.50"),
        )

        self.payment_user2 = Payment.objects.create(
            status=Payment.StatusChoices.PENDING,
            type=Payment.TypeChoices.PAYMENT,
            borrowing=self.borrowing2,
            session_url="https://checkout.stripe.com/pay/session_2",
            session_id="cs_test_2",
            money_to_pay=Decimal("12.50"),
        )
