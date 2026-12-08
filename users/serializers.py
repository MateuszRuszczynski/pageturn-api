from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

PASSWORD_KWARGS = {
    "write_only": True,
    "min_length": 8,
    "style": {"input_type": "password"},
}


def check_password_strength(password, user):
    try:
        validate_password(password, user=user)
    except DjangoValidationError as error:
        raise serializers.ValidationError({"password": error.messages})


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = get_user_model()
        fields = (
            "id",
            "email",
            "password",
            "first_name",
            "last_name",
        )
        extra_kwargs = {"password": PASSWORD_KWARGS}

    def validate(self, attrs):
        user_data = {k: v for k, v in attrs.items() if k != "password"}
        check_password_strength(
            attrs["password"], get_user_model()(**user_data)
        )
        return attrs

    def create(self, validated_data):
        return get_user_model().objects.create_user(**validated_data)


class UserManageSerializer(serializers.ModelSerializer):
    current_password = serializers.CharField(
        write_only=True,
        required=False,
        style={"input_type": "password"},
    )

    class Meta:
        model = get_user_model()
        fields = (
            "id",
            "email",
            "first_name",
            "last_name",
            "password",
            "current_password",
        )
        read_only_fields = ("id", "email")
        extra_kwargs = {"password": {**PASSWORD_KWARGS, "required": False}}

    def validate(self, attrs):
        current_password = attrs.pop("current_password", None)
        password = attrs.get("password")

        if password:
            if self.instance.email == settings.DEMO_ACCOUNT_EMAIL:
                raise serializers.ValidationError(
                    {"password": "The demo account password is fixed."}
                )
            if not current_password or not self.instance.check_password(
                current_password
            ):
                raise serializers.ValidationError(
                    {"current_password": "Enter your current password."}
                )
            check_password_strength(password, self.instance)

        return attrs

    def update(self, instance, validated_data):
        password = validated_data.pop("password", None)
        if password:
            instance.set_password(password)
        return super().update(instance, validated_data)
