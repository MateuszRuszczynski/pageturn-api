from django.test import TestCase

from books.serializers import BookSerializer


class BookSerializerTests(TestCase):
    def setUp(self):
        self.valid_payload = {
            "title": "The Hobbit",
            "author": "J.R.R. Tolkien",
            "cover": "Hardcover",
            "inventory": 5,
            "daily_fee": 12.50,
        }

    def test_serializer_with_valid_payload(self):
        serializer = BookSerializer(data=self.valid_payload)
        self.assertTrue(serializer.is_valid())
        self.assertEqual(
            serializer.validated_data["title"], self.valid_payload["title"]
        )

    def test_serializer_accepts_numeric_title(self):
        payload = {**self.valid_payload, "title": "1984"}

        serializer = BookSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_serializer_accepts_single_name_author(self):
        payload = {**self.valid_payload, "author": "Homer"}

        serializer = BookSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_serializer_accepts_lowercase_particle_in_author(self):
        payload = {**self.valid_payload, "author": "Ludwig van Beethoven"}

        serializer = BookSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_serializer_validation_fails_negative_inventory(self):
        invalid_payload = self.valid_payload.copy()
        invalid_payload["inventory"] = -5

        serializer = BookSerializer(data=invalid_payload)
        self.assertFalse(serializer.is_valid())
        self.assertIn("inventory", serializer.errors)

    def test_serializer_allows_zero_inventory(self):
        valid_zero_payload = self.valid_payload.copy()
        valid_zero_payload["inventory"] = 0

        serializer = BookSerializer(data=valid_zero_payload)
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["inventory"], 0)
