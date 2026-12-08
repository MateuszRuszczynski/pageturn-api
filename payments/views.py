import stripe
from django.conf import settings
from drf_spectacular.utils import (
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
    inline_serializer,
)
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from payments.models import Payment
from payments.serializers import PaymentSerializer
from payments.services import (
    handle_stripe_event,
    has_lapsed_session,
    mark_session_paid,
    renew_payment_session,
    sync_session_status,
)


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
    throttle_scope = None

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Payment.objects.none()

        queryset = Payment.objects.order_by("-id").select_related(
            "borrowing__book", "borrowing__user"
        )
        if not self.request.user.is_staff:
            return queryset.filter(borrowing__user=self.request.user)
        return queryset

    @extend_schema(
        summary="Confirm a payment after the Stripe redirect",
        parameters=[
            OpenApiParameter(
                name="session_id",
                type=str,
                required=True,
                description="Checkout session id from the redirect URL.",
            )
        ],
        responses={
            200: inline_serializer(
                name="PaymentSuccess",
                fields={
                    "detail": serializers.CharField(),
                    "status": serializers.CharField(),
                },
            )
        },
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="success",
        permission_classes=[AllowAny],
        authentication_classes=[],
        throttle_classes=[ScopedRateThrottle],
        throttle_scope="payment_verify",
    )
    def success(self, request):
        session_id = request.query_params.get("session_id")
        if not session_id:
            return Response(
                {"detail": "Missing session_id"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            Payment.objects.get(session_id=session_id)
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
            mark_session_paid(session_id)
            return Response(
                {
                    "detail": "Payment successful!",
                    "status": Payment.StatusChoices.PAID,
                }
            )

        return Response(
            {"detail": "Payment pending"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    @extend_schema(
        summary="Landing page for a cancelled checkout",
        responses={
            200: inline_serializer(
                name="PaymentCancel",
                fields={"detail": serializers.CharField()},
            )
        },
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

    @extend_schema(
        summary="Renew a payment session",
        description=(
            "Create a new Stripe checkout session for an expired payment "
            "or for a payment whose session could not be created."
        ),
        request=None,
        responses=PaymentSerializer,
    )
    @action(methods=["POST"], detail=True, url_path="renew")
    def renew(self, request, pk=None):
        payment = self.get_object()

        if has_lapsed_session(payment):
            try:
                sync_session_status(payment)
            except stripe.error.StripeError:
                return Response(
                    {"detail": "Could not verify payment with Stripe"},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            payment.refresh_from_db()

        renewable = payment.status == Payment.StatusChoices.EXPIRED or (
            payment.status == Payment.StatusChoices.PENDING
            and not payment.session_url
        )
        if not renewable:
            return Response(
                {"detail": "This payment does not need a new session."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not renew_payment_session(payment, request):
            return Response(
                {"detail": "Could not create a Stripe session."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(self.get_serializer(payment).data)

    @extend_schema(exclude=True)
    @action(
        methods=["POST"],
        detail=False,
        url_path="webhook",
        permission_classes=[AllowAny],
        authentication_classes=[],
        throttle_classes=[],
    )
    def webhook(self, request):
        if not settings.STRIPE_WEBHOOK_SECRET:
            return Response(
                {"detail": "Webhook is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            event = stripe.Webhook.construct_event(
                request.body,
                request.META.get("HTTP_STRIPE_SIGNATURE", ""),
                settings.STRIPE_WEBHOOK_SECRET,
            )
        except (ValueError, stripe.SignatureVerificationError):
            return Response(
                {"detail": "Invalid payload or signature."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        handle_stripe_event(event)
        return Response(status=status.HTTP_200_OK)
