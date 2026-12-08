from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from borrowings import services
from borrowings.filters import BorrowingFilter
from borrowings.models import Borrowing
from borrowings.serializers import (
    BorrowingCreateSerializer,
    BorrowingReadSerializer,
)


@extend_schema_view(
    list=extend_schema(
        summary="List borrowings",
        description=(
            "Retrieve a list of borrowings. Regular users see only their "
            "own, while Admins get a global view. Supports filtering by "
            "`user_id` and `is_active`."
        ),
    ),
    retrieve=extend_schema(
        summary="Get borrowing details",
        description=(
            "Retrieve detailed information about a specific borrowing "
            "record, including nested book data."
        ),
    ),
    create=extend_schema(
        summary="Create a new borrowing",
        description=(
            "Allow authenticated users to borrow a book. Validates book "
            "inventory, automatically calculates the expected return date, "
            "and initializes a Stripe payment session."
        ),
        responses={201: BorrowingReadSerializer},
    ),
    return_book=extend_schema(
        summary="Return a borrowed book",
        description=(
            "Endpoint to handle book returns. If the return is overdue, "
            "the system automatically calculates a fine and generates an "
            "associated Stripe payment session."
        ),
        request=None,
        responses=BorrowingReadSerializer,
    ),
)
@extend_schema(tags=["Borrowings & Returns"])
class BorrowingViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = (IsAuthenticated,)

    filterset_class = BorrowingFilter

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Borrowing.objects.none()

        queryset = Borrowing.objects.select_related(
            "book", "user"
        ).prefetch_related("payments")
        if not self.request.user.is_staff:
            queryset = queryset.filter(user=self.request.user)
        return queryset.order_by("-borrow_date", "-id")

    def get_serializer_class(self):
        if self.action in ("list", "retrieve", "return_book"):
            return BorrowingReadSerializer
        return BorrowingCreateSerializer

    @action(methods=["POST"], detail=True, url_path="return")
    def return_book(self, request, pk=None):
        borrowing = self.get_object()

        try:
            borrowing = services.return_book(borrowing, request)
        except services.BorrowingAlreadyReturned:
            return Response(
                {"detail": "This book has already been returned."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = self.get_serializer(borrowing)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        self.perform_create(serializer)

        return_serializer = BorrowingReadSerializer(
            serializer.instance, context={"request": request}
        )
        headers = self.get_success_headers(return_serializer.data)
        return Response(
            return_serializer.data,
            status=status.HTTP_201_CREATED,
            headers=headers,
        )
