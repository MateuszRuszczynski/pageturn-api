from rest_framework import status
from rest_framework.exceptions import APIException


class PaymentGatewayError(APIException):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_detail = (
        "External billing gateway session creation failed. "
        "Transaction aborted."
    )
    default_code = "payment_gateway_error"
