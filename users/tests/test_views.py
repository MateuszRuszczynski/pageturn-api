from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

User = get_user_model()


class PublicUserApiTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.register_url = reverse("user:create")
        self.user_data = {
            "email": "register@example.com",
            "password": "SecurePassword123!",
            "first_name": "John",
            "last_name": "Doe",
        }

    def test_create_user_success(self):
        response = self.client.post(self.register_url, self.user_data)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("id", response.data)
        self.assertEqual(response.data["email"], self.user_data["email"])
        self.assertNotIn("password", response.data)

        user_exists = User.objects.filter(
            email=self.user_data["email"]
        ).exists()
        self.assertTrue(user_exists)

    def test_create_user_fails_with_invalid_data(self):
        invalid_data = self.user_data.copy()
        invalid_data["password"] = "short"

        response = self.client.post(self.register_url, invalid_data)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)

    def test_password_equal_to_email_is_rejected(self):
        data = {**self.user_data, "password": self.user_data["email"]}

        response = self.client.post(self.register_url, data)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)


class PrivateUserApiTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.me_url = reverse("user:user_account")

        self.user = User.objects.create_user(
            email="profile@example.com",
            password="SecurePassword123!",
            first_name="Kevin",
            last_name="Smith",
        )

    def test_retrieve_profile_unauthorized(self):
        response = self.client.get(self.me_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_retrieve_profile_success(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.get(self.me_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], self.user.email)
        self.assertEqual(response.data["first_name"], self.user.first_name)
        self.assertNotIn("password", response.data)

    def test_update_profile_success(self):
        self.client.force_authenticate(user=self.user)
        update_data = {"first_name": "Jack", "last_name": "Sparrow"}

        response = self.client.patch(self.me_url, update_data)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Jack")
        self.assertEqual(self.user.last_name, "Sparrow")

    def test_email_cannot_be_changed(self):
        self.client.force_authenticate(user=self.user)

        response = self.client.patch(
            self.me_url, {"email": "other@example.com"}
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], "profile@example.com")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "profile@example.com")

    def change_password(self, **data):
        self.client.force_authenticate(user=self.user)
        response = self.client.patch(self.me_url, data)
        self.user.refresh_from_db()
        return response

    def test_password_can_be_changed(self):
        response = self.change_password(
            current_password="SecurePassword123!",
            password="BrandNewPassword987!",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn("password", response.data)
        self.assertTrue(self.user.check_password("BrandNewPassword987!"))

    @override_settings(DEMO_ACCOUNT_EMAIL="profile@example.com")
    def test_demo_account_password_cannot_be_changed(self):
        response = self.change_password(
            current_password="SecurePassword123!",
            password="BrandNewPassword987!",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(self.user.check_password("SecurePassword123!"))

    def test_password_change_requires_current_password(self):
        for data in ({}, {"current_password": "wrong"}):
            response = self.change_password(
                password="BrandNewPassword987!", **data
            )

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn("current_password", response.data)
        self.assertTrue(self.user.check_password("SecurePassword123!"))

    def test_new_password_is_validated(self):
        response = self.change_password(
            current_password="SecurePassword123!",
            password="profile@example.com",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)


class JwtHeaderAuthTests(APITestCase):
    def test_token_obtained_via_login_works_in_authorization_header(self):
        User.objects.create_user(
            email="jwt@example.com", password="SecurePassword123!"
        )
        response = self.client.post(
            reverse("user:token"),
            {"email": "jwt@example.com", "password": "SecurePassword123!"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        me_url = reverse("user:user_account")
        self.assertEqual(
            self.client.get(me_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {response.data['access']}"
        )
        response = self.client.get(me_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], "jwt@example.com")

    def test_password_change_revokes_issued_tokens(self):
        user = User.objects.create_user(
            email="revoke@example.com", password="SecurePassword123!"
        )
        credentials = {
            "email": "revoke@example.com",
            "password": "SecurePassword123!",
        }
        tokens = self.client.post(reverse("user:token"), credentials).data
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {tokens['access']}"
        )
        me_url = reverse("user:user_account")

        user.set_password("BrandNewPassword987!")
        user.save()

        self.assertEqual(
            self.client.get(me_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.client.credentials()
        refreshed = self.client.post(
            reverse("user:token_refresh"), {"refresh": tokens["refresh"]}
        )
        if refreshed.status_code == status.HTTP_200_OK:
            self.client.credentials(
                HTTP_AUTHORIZATION=f"Bearer {refreshed.data['access']}"
            )
            self.assertEqual(
                self.client.get(me_url).status_code,
                status.HTTP_401_UNAUTHORIZED,
            )
