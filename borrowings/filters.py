import django_filters
from django_filters.widgets import BooleanWidget

from borrowings.models import Borrowing


class BorrowingFilter(django_filters.FilterSet):
    is_active = django_filters.BooleanFilter(
        field_name="actual_return_date",
        lookup_expr="isnull",
        widget=BooleanWidget,
    )
    user_id = django_filters.NumberFilter(method="filter_user_id")

    class Meta:
        model = Borrowing
        fields = ("is_active", "user_id")

    def filter_user_id(self, queryset, name, value):
        if self.request.user.is_staff:
            return queryset.filter(user_id=value)
        return queryset
