from datetime import timedelta

from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from books.serializers import BookSerializer
from borrowings.models import Borrowing
from borrowings.services import borrow_book
from payments.serializers import PaymentSerializer


class BorrowingReadSerializer(serializers.ModelSerializer):
    book = BookSerializer(read_only=True)
    user = serializers.EmailField(source="user.email", read_only=True)
    payments = PaymentSerializer(many=True, read_only=True)

    class Meta:
        model = Borrowing
        fields = (
            "id",
            "borrow_date",
            "expected_return_date",
            "actual_return_date",
            "book",
            "user",
            "payments",
        )
        read_only_fields = fields


class BorrowingCreateSerializer(serializers.ModelSerializer):
    expected_return_date = serializers.DateField(required=False)

    class Meta:
        model = Borrowing
        fields = ("id", "book", "expected_return_date")

    def validate(self, attrs):
        expected_date = attrs.get("expected_return_date")

        if expected_date:
            if expected_date < timezone.localdate():
                raise ValidationError(
                    {
                        "expected_return_date": "The expected return date "
                        "cannot be in the past."
                    }
                )
        else:
            attrs["expected_return_date"] = timezone.localdate() + timedelta(
                days=14
            )

        book = attrs["book"]
        if book.inventory <= 0:
            raise ValidationError(
                {"book": f"Sorry, '{book.title}' is currently out of stock."}
            )

        return attrs

    def create(self, validated_data):
        return borrow_book(
            user=validated_data["user"],
            book=validated_data["book"],
            expected_return_date=validated_data["expected_return_date"],
            request=self.context.get("request"),
        )
