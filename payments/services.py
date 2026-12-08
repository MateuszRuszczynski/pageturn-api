import logging
from datetime import timedelta

import stripe
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from payments.models import Payment

logger = logging.getLogger(__name__)


def create_stripe_checkout_session(
    payment: Payment, request, idempotency_key: str | None = None
) -> dict:
    success_url = (
        request.build_absolute_uri(reverse("api:payment-success"))
        + "?session_id={CHECKOUT_SESSION_ID}"
    )

    cancel_url = request.build_absolute_uri(reverse("api:payment-cancel"))

    amount_in_cents = int(payment.money_to_pay * 100)
    expires_at = timezone.now() + timedelta(
        minutes=settings.STRIPE_SESSION_TTL_MINUTES
    )

    try:
        session = stripe.checkout.Session.create(
            allowed_payment_method_types=["card"],
            line_items=[
                {
                    "price_data": {
                        "currency": settings.PAYMENT_CURRENCY,
                        "product_data": {
                            "name": (
                                f"Library {payment.get_type_display()} Fee"
                            ),
                            "description": (
                                "Payment for Borrowing ID: "
                                f"{payment.borrowing.id}"
                            ),
                        },
                        "unit_amount": amount_in_cents,
                    },
                    "quantity": 1,
                }
            ],
            mode="payment",
            success_url=success_url,
            cancel_url=cancel_url,
            expires_at=int(expires_at.timestamp()),
            metadata={"payment_id": payment.id},
            idempotency_key=idempotency_key or f"payment-{payment.pk}",
        )

        return {
            "session_url": session.url,
            "session_id": session.id,
            "expires_at": expires_at,
        }

    except stripe.error.StripeError as e:
        logger.error("Stripe session creation failed: %s", e)
        return {}


def renew_payment_session(payment: Payment, request) -> bool:
    stripe_data = create_stripe_checkout_session(
        payment,
        request,
        idempotency_key=(
            f"payment-{payment.pk}-renew-{payment.session_id or 'none'}"
        ),
    )
    if not stripe_data:
        return False

    payment.session_url = stripe_data["session_url"]
    payment.session_id = stripe_data["session_id"]
    payment.expires_at = stripe_data["expires_at"]
    payment.status = Payment.StatusChoices.PENDING
    payment.save(
        update_fields=["session_url", "session_id", "expires_at", "status"]
    )
    return True


def mark_session_paid(session_id: str) -> int:
    return (
        Payment.objects.filter(session_id=session_id)
        .exclude(status=Payment.StatusChoices.PAID)
        .update(status=Payment.StatusChoices.PAID)
    )


def mark_session_expired(session_id: str) -> int:
    return Payment.objects.filter(
        session_id=session_id, status=Payment.StatusChoices.PENDING
    ).update(status=Payment.StatusChoices.EXPIRED)


def has_lapsed_session(payment: Payment) -> bool:
    return bool(
        payment.status == Payment.StatusChoices.PENDING
        and payment.session_id
        and payment.expires_at
        and payment.expires_at < timezone.now()
    )


def sync_session_status(payment: Payment) -> None:
    session = stripe.checkout.Session.retrieve(payment.session_id)
    if session.payment_status == "paid":
        mark_session_paid(payment.session_id)
    else:
        mark_session_expired(payment.session_id)


def handle_stripe_event(event) -> None:
    session = event["data"]["object"]
    event_type = event["type"]

    if event_type in (
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    ):
        if getattr(session, "payment_status", None) == "paid":
            mark_session_paid(session["id"])
    elif event_type == "checkout.session.expired":
        mark_session_expired(session["id"])


def has_unsettled_payments(user) -> bool:
    return (
        Payment.objects.filter(borrowing__user=user)
        .exclude(status=Payment.StatusChoices.PAID)
        .exists()
    )
