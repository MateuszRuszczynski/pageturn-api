import hashlib
import hmac
import json
import time
from datetime import timedelta
from unittest.mock import MagicMock, patch

import stripe
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from payments.models import Payment
from payments.services import has_unsettled_payments
from payments.tasks import expire_stale_payments
from payments.tests.base import PaymentTestBase

SECRET = "whsec_test"
WEBHOOK_URL = reverse("api:payment-webhook")
STRIPE_CREATE = "payments.services.stripe.checkout.Session.create"
STRIPE_RETRIEVE = "payments.services.stripe.checkout.Session.retrieve"


def signed_post(client, event_type, session, secret=SECRET):
    payload = json.dumps(
        {"type": event_type, "data": {"object": session}}
    ).encode()
    timestamp = int(time.time())
    signature = hmac.new(
        secret.encode(),
        f"{timestamp}.{payload.decode()}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return client.post(
        WEBHOOK_URL,
        data=payload,
        content_type="application/json",
        HTTP_STRIPE_SIGNATURE=f"t={timestamp},v1={signature}",
    )


@override_settings(STRIPE_WEBHOOK_SECRET=SECRET)
class WebhookTests(PaymentTestBase):
    def test_completed_event_marks_payment_paid(self):
        response = signed_post(
            self.client,
            "checkout.session.completed",
            {"id": "cs_test_1", "payment_status": "paid"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment_user1.refresh_from_db()
        self.assertEqual(self.payment_user1.status, Payment.StatusChoices.PAID)

    def test_completed_event_is_idempotent(self):
        session = {"id": "cs_test_1", "payment_status": "paid"}

        signed_post(self.client, "checkout.session.completed", session)
        response = signed_post(
            self.client, "checkout.session.completed", session
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment_user1.refresh_from_db()
        self.assertEqual(self.payment_user1.status, Payment.StatusChoices.PAID)

    def test_unpaid_completed_event_keeps_payment_pending(self):
        signed_post(
            self.client,
            "checkout.session.completed",
            {"id": "cs_test_1", "payment_status": "unpaid"},
        )

        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.PENDING
        )

    def test_expired_event_marks_payment_expired(self):
        signed_post(
            self.client, "checkout.session.expired", {"id": "cs_test_1"}
        )

        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.EXPIRED
        )

    def test_expired_event_does_not_touch_paid_payment(self):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            status=Payment.StatusChoices.PAID
        )

        signed_post(
            self.client, "checkout.session.expired", {"id": "cs_test_1"}
        )

        self.payment_user1.refresh_from_db()
        self.assertEqual(self.payment_user1.status, Payment.StatusChoices.PAID)

    def test_invalid_signature_is_rejected(self):
        response = signed_post(
            self.client,
            "checkout.session.completed",
            {"id": "cs_test_1", "payment_status": "paid"},
            secret="wrong",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.PENDING
        )

    def test_missing_signature_is_rejected(self):
        response = self.client.post(
            WEBHOOK_URL, data={"type": "x"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(STRIPE_WEBHOOK_SECRET="")
    def test_webhook_without_secret_is_disabled(self):
        response = signed_post(
            self.client,
            "checkout.session.completed",
            {"id": "cs_test_1", "payment_status": "paid"},
            secret="",
        )

        self.assertEqual(
            response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE
        )
        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.PENDING
        )


class RenewTests(PaymentTestBase):
    def renew_url(self, payment):
        return reverse("api:payment-renew", args=[payment.pk])

    def session(self):
        return MagicMock(url="https://stripe.test/new", id="cs_new")

    def renew_lapsed_payment(self):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.client.force_authenticate(self.user1)
        response = self.client.post(self.renew_url(self.payment_user1))
        self.payment_user1.refresh_from_db()
        return response

    @patch(STRIPE_RETRIEVE)
    @patch(STRIPE_CREATE)
    def test_lapsed_pending_payment_gets_new_session(self, create, retrieve):
        retrieve.return_value = MagicMock(payment_status="unpaid")
        create.return_value = self.session()

        response = self.renew_lapsed_payment()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.payment_user1.session_id, "cs_new")
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.PENDING
        )

    @patch(STRIPE_RETRIEVE)
    @patch(STRIPE_CREATE)
    def test_lapsed_but_paid_session_is_not_renewed(self, create, retrieve):
        retrieve.return_value = MagicMock(payment_status="paid")

        response = self.renew_lapsed_payment()

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.payment_user1.status, Payment.StatusChoices.PAID)
        create.assert_not_called()

    @patch(STRIPE_RETRIEVE)
    @patch(STRIPE_CREATE)
    def test_lapsed_session_is_kept_when_stripe_is_down(
        self, create, retrieve
    ):
        retrieve.side_effect = stripe.error.APIConnectionError("down")

        response = self.renew_lapsed_payment()

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(self.payment_user1.session_id, "cs_test_1")
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.PENDING
        )
        create.assert_not_called()

    @patch(STRIPE_CREATE)
    def test_expired_payment_gets_new_session(self, create):
        create.return_value = self.session()
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            status=Payment.StatusChoices.EXPIRED
        )
        self.client.force_authenticate(self.user1)

        response = self.client.post(self.renew_url(self.payment_user1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.PENDING
        )
        self.assertEqual(self.payment_user1.session_id, "cs_new")
        self.assertEqual(
            self.payment_user1.session_url, "https://stripe.test/new"
        )
        self.assertGreater(self.payment_user1.expires_at, timezone.now())

    @patch(STRIPE_CREATE)
    def test_pending_payment_without_session_can_be_renewed(self, create):
        create.return_value = self.session()
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            session_url=None, session_id=None
        )
        self.client.force_authenticate(self.user1)

        response = self.client.post(self.renew_url(self.payment_user1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @patch(STRIPE_CREATE)
    def test_active_payment_cannot_be_renewed(self, create):
        self.client.force_authenticate(self.user1)

        response = self.client.post(self.renew_url(self.payment_user1))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        create.assert_not_called()

    @patch(STRIPE_CREATE)
    def test_paid_payment_cannot_be_renewed(self, create):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            status=Payment.StatusChoices.PAID
        )
        self.client.force_authenticate(self.user1)

        response = self.client.post(self.renew_url(self.payment_user1))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(STRIPE_CREATE)
    def test_other_users_payment_is_not_found(self, create):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            status=Payment.StatusChoices.EXPIRED
        )
        self.client.force_authenticate(self.user2)

        response = self.client.post(self.renew_url(self.payment_user1))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        create.assert_not_called()

    def test_renew_requires_authentication(self):
        response = self.client.post(self.renew_url(self.payment_user1))

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    @patch(STRIPE_CREATE)
    def test_stripe_failure_returns_502(self, create):
        create.side_effect = stripe.error.APIConnectionError("down")
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            status=Payment.StatusChoices.EXPIRED
        )
        self.client.force_authenticate(self.user1)

        response = self.client.post(self.renew_url(self.payment_user1))

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.EXPIRED
        )


class ExpireStalePaymentsTests(PaymentTestBase):
    def make_stale(self, **extra):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1), **extra
        )

    @patch("payments.tasks.stripe.checkout.Session.retrieve")
    def test_unpaid_stale_payment_expires(self, retrieve):
        retrieve.return_value = MagicMock(payment_status="unpaid")
        self.make_stale()

        expire_stale_payments()

        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.EXPIRED
        )

    @patch("payments.tasks.stripe.checkout.Session.retrieve")
    def test_paid_stale_payment_is_marked_paid(self, retrieve):
        retrieve.return_value = MagicMock(payment_status="paid")
        self.make_stale()

        expire_stale_payments()

        self.payment_user1.refresh_from_db()
        self.assertEqual(self.payment_user1.status, Payment.StatusChoices.PAID)

    @patch("payments.tasks.stripe.checkout.Session.retrieve")
    def test_fresh_payment_is_left_alone(self, retrieve):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            expires_at=timezone.now() + timedelta(hours=1)
        )

        expire_stale_payments()

        retrieve.assert_not_called()
        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.PENDING
        )

    @patch("payments.tasks.stripe.checkout.Session.retrieve")
    def test_stripe_error_leaves_payment_pending(self, retrieve):
        retrieve.side_effect = stripe.error.APIConnectionError("down")
        self.make_stale()

        expire_stale_payments()

        self.payment_user1.refresh_from_db()
        self.assertEqual(
            self.payment_user1.status, Payment.StatusChoices.PENDING
        )


class UnsettledPaymentsTests(PaymentTestBase):
    def test_pending_payment_is_unsettled(self):
        self.assertTrue(has_unsettled_payments(self.user1))

    def test_expired_payment_still_blocks(self):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            status=Payment.StatusChoices.EXPIRED
        )

        self.assertTrue(has_unsettled_payments(self.user1))

    def test_paid_payment_does_not_block(self):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            status=Payment.StatusChoices.PAID
        )

        self.assertFalse(has_unsettled_payments(self.user1))

    def test_expired_fine_still_blocks(self):
        Payment.objects.filter(pk=self.payment_user1.pk).update(
            status=Payment.StatusChoices.EXPIRED,
            type=Payment.TypeChoices.FINE,
        )

        self.assertTrue(has_unsettled_payments(self.user1))

    def test_other_users_payments_do_not_block(self):
        Payment.objects.filter(borrowing__user=self.user2).delete()

        self.assertFalse(has_unsettled_payments(self.user2))
