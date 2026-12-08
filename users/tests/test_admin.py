from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from books.models import Book
from borrowings.models import Borrowing
from payments.models import Payment


class AdminTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            email="admin@library.com", password="AdminPassword123!"
        )
        book = Book.objects.create(
            title="Dune",
            author="Frank Herbert",
            cover="SOFT",
            inventory=1,
            daily_fee=Decimal("1.00"),
        )
        borrowing = Borrowing.objects.create(
            user=self.admin, book=book, expected_return_date=date.today()
        )
        Payment.objects.create(
            type=Payment.TypeChoices.PAYMENT,
            borrowing=borrowing,
            money_to_pay=Decimal("1.00"),
        )
        self.client.force_login(self.admin)

    def test_list_pages_open(self):
        for model in (
            "books_book",
            "borrowings_borrowing",
            "payments_payment",
            "users_user",
        ):
            url = reverse(f"admin:{model}_changelist")
            self.assertEqual(self.client.get(url).status_code, 200, model)

    def test_user_can_be_added_and_edited(self):
        response = self.client.post(
            reverse("admin:users_user_add"),
            {
                "email": "new@library.com",
                "usable_password": "true",
                "password1": "StrongPass123!",
                "password2": "StrongPass123!",
            },
        )

        self.assertEqual(response.status_code, 302)
        user = get_user_model().objects.get(email="new@library.com")
        self.assertTrue(user.check_password("StrongPass123!"))
        url = reverse("admin:users_user_change", args=[user.pk])
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_borrowings_and_payments_are_read_only(self):
        for model in ("borrowings_borrowing", "payments_payment"):
            url = reverse(f"admin:{model}_add")
            self.assertEqual(self.client.get(url).status_code, 403, model)
