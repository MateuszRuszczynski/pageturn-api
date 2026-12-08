import logging

import stripe
from celery import shared_task
from django.utils import timezone

from payments.models import Payment
from payments.services import sync_session_status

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
            sync_session_status(payment)
        except stripe.error.StripeError:
            logger.warning(
                "Could not verify session of payment %s.", payment.pk
            )
