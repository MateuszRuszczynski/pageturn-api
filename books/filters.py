import django_filters

from books.models import Book


class BookFilter(django_filters.FilterSet):
    title = django_filters.CharFilter(lookup_expr="icontains")
    author = django_filters.CharFilter(lookup_expr="icontains")
    cover = django_filters.ChoiceFilter(
        choices=[(label, label) for label in Book.COVER_CHOICES.values()],
        method="filter_cover",
    )
    available = django_filters.BooleanFilter(method="filter_available")

    class Meta:
        model = Book
        fields = ("title", "author", "cover", "available")

    def filter_cover(self, queryset, name, value):
        codes = [
            code
            for code, label in Book.COVER_CHOICES.items()
            if label == value
        ]
        return queryset.filter(cover__in=codes)

    def filter_available(self, queryset, name, value):
        if value:
            return queryset.filter(inventory__gt=0)
        return queryset.filter(inventory=0)
