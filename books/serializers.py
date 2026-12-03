from rest_framework import serializers

from books.models import Book


class BookSerializer(serializers.ModelSerializer):
    class Meta:
        model = Book
        fields = ("id", "title", "author", "cover", "inventory", "daily_fee")

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation["cover"] = instance.get_cover_display()
        return representation
