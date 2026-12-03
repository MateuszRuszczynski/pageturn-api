import logging

import stripe
from celery import shared_task
from django.utils import timezone

from payments.models import Payment
from payments.services import mark_session_expired, mark_session_paid

logger = logging.getLogger(__name__)


@shared_task
def expire_stale_payments():
    stale = Payment.objects.filter(
        status=Payment.StatusChoices.PENDING,
        expires_at__lt=timezone.now(),
        session_id__isnull=False,
    )

    for payment in stale:
        try:
            session = stripe.checkout.Session.retrieve(payment.session_id)
        except stripe.error.StripeError:
            logger.warning(
                "Could not verify session of payment %s.", payment.pk
            )
            continue

        if session.payment_status == "paid":
            mark_session_paid(payment.session_id)
        else:
            mark_session_expired(payment.session_id)
