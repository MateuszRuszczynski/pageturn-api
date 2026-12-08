from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import generics, permissions
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.views import (
    TokenObtainPairView,
    TokenRefreshView,
)

from . import serializers


@extend_schema_view(
    post=extend_schema(
        summary="Register a new user",
        description=(
            "Allows anonymous visitors to register a new account on the "
            "library platform using their email."
        ),
    )
)
@extend_schema(tags=["Users & Authentication"])
class UserCreateView(generics.CreateAPIView):
    permission_classes = (permissions.AllowAny,)
    serializer_class = serializers.UserSerializer
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "register"


@extend_schema_view(
    get=extend_schema(
        summary="Get current user profile",
        description=(
            "Retrieve profile details for the currently authenticated "
            "user session."
        ),
    ),
    put=extend_schema(
        summary="Update profile completely",
        description=(
            "Fully update the current user's registration details (PUT)."
        ),
    ),
    patch=extend_schema(
        summary="Update profile partially",
        description=(
            "Partially modify specific account profile values (PATCH). "
            "Changing `password` also requires `current_password`."
        ),
    ),
)
@extend_schema(tags=["Users & Authentication"])
class UserProfileView(generics.RetrieveUpdateAPIView):
    permission_classes = (permissions.IsAuthenticated,)
    serializer_class = serializers.UserManageSerializer

    def get_object(self):
        return self.request.user


class ThrottledTokenObtainPairView(TokenObtainPairView):
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "login"


class ThrottledTokenRefreshView(TokenRefreshView):
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "login"
