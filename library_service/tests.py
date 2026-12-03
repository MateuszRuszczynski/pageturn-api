from unittest.mock import patch

from django.test import TestCase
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
