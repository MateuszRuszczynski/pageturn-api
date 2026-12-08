from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework.throttling import ScopedRateThrottle


class HealthTests(TestCase):
    def test_health_reports_ok(self):
        response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    @patch("library_service.views.cache")
    def test_health_reports_cache_failure(self, cache):
        cache.set.side_effect = ConnectionError

        response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["cache"], "error")


class ThrottleTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.client = APIClient()

    def test_login_is_rate_limited(self):
        rates = {**ScopedRateThrottle.THROTTLE_RATES, "login": "2/min"}
        with patch.object(ScopedRateThrottle, "THROTTLE_RATES", rates):
            codes = [
                self.client.post(
                    reverse("user:token"),
                    {"email": "x@example.com", "password": "bad"},
                ).status_code
                for _ in range(3)
            ]

        self.assertEqual(codes, [401, 401, 429])

    def login_codes(self, forwarded_for):
        rates = {**ScopedRateThrottle.THROTTLE_RATES, "login": "2/min"}
        with patch.object(ScopedRateThrottle, "THROTTLE_RATES", rates):
            return [
                self.client.post(
                    reverse("user:token"),
                    {"email": "x@example.com", "password": "bad"},
                    HTTP_X_FORWARDED_FOR=value,
                ).status_code
                for value in forwarded_for
            ]

    def test_spoofed_forwarded_for_does_not_reset_the_limit(self):
        proxies = settings.REST_FRAMEWORK.get("NUM_PROXIES") or 0
        appended = ", 203.0.113.7" * proxies

        codes = self.login_codes([f"10.0.0.{i}{appended}" for i in range(3)])

        self.assertEqual(codes, [401, 401, 429])

    def test_client_address_comes_from_the_trusted_proxy_entry(self):
        rest = {**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}
        with override_settings(REST_FRAMEWORK=rest):
            same = self.login_codes(
                [f"10.0.0.{i}, 203.0.113.7" for i in range(3)]
            )
            other = self.login_codes(["203.0.113.8"])

        self.assertEqual(same, [401, 401, 429])
        self.assertEqual(other, [401])

    def test_registration_is_rate_limited(self):
        rates = {**ScopedRateThrottle.THROTTLE_RATES, "register": "1/hour"}
        with patch.object(ScopedRateThrottle, "THROTTLE_RATES", rates):
            codes = [
                self.client.post(
                    reverse("user:create"),
                    {
                        "email": f"u{i}@example.com",
                        "password": "StrongPass123!",
                    },
                ).status_code
                for i in range(2)
            ]

        self.assertEqual(codes, [201, 429])
