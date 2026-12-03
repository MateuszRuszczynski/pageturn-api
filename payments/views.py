import stripe
from django.conf import settings
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from payments.models import Payment
from payments.serializers import PaymentSerializer

stripe.api_key = getattr(settings, "STRIPE_SECRET_KEY", "")


@extend_schema_view(
    list=extend_schema(
        summary="List user payments",
        description=(
            "Retrieve Stripe transaction history. Regular users see only "
            "their own payment logs, while Admins see all platform "
            "financial logs."
        ),
    ),
    retrieve=extend_schema(
        summary="Get payment details",
        description=(
            "Retrieve detailed information regarding a payment transaction, "
            "its status, amount, and corresponding Stripe checkout URLs."
        ),
    ),
)
@extend_schema(tags=["Stripe Payments"])
class PaymentViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = PaymentSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        queryset = Payment.objects.select_related(
            "borrowing__book", "borrowing__user"
        )
        if not self.request.user.is_staff:
            return queryset.filter(borrowing__user=self.request.user)
        return queryset

    @action(
        methods=["GET"],
        detail=False,
        url_path="success",
        permission_classes=[AllowAny],
        authentication_classes=[],
    )
    def success(self, request):
        session_id = request.query_params.get("session_id")
        if not session_id:
            return Response(
                {"detail": "Missing session_id"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            payment = Payment.objects.get(session_id=session_id)
        except Payment.DoesNotExist:
            return Response(
                {"detail": "Payment not found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            session = stripe.checkout.Session.retrieve(session_id)
        except stripe.error.StripeError:
            return Response(
                {"detail": "Could not verify payment with Stripe"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if session.payment_status == "paid":
            payment.status = Payment.StatusChoices.PAID
            payment.save(update_fields=["status"])
            return Response(
                {
                    "detail": "Payment successful!",
                    "status": payment.status,
                }
            )

        return Response(
            {"detail": "Payment pending"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    @action(
        methods=["GET"],
        detail=False,
        url_path="cancel",
        permission_classes=[AllowAny],
        authentication_classes=[],
    )
    def cancel(self, request):
        return Response({"detail": "Payment process was paused or cancelled."})
