from rest_framework import serializers

from books.models import Book


class CoverField(serializers.ChoiceField):
    def __init__(self, **kwargs):
        self.codes = {
            label: code for code, label in Book.COVER_CHOICES.items()
        }
        super().__init__(choices=list(self.codes), **kwargs)

    def to_internal_value(self, data):
        return self.codes[super().to_internal_value(data)]

    def to_representation(self, value):
        return Book.COVER_CHOICES[value]


class BookSerializer(serializers.ModelSerializer):
    cover = CoverField()

    class Meta:
        model = Book
        fields = ("id", "title", "author", "cover", "inventory", "daily_fee")
