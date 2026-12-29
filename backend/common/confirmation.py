from django.utils.crypto import constant_time_compare
from rest_framework.exceptions import APIException


class ConfirmationRequired(APIException):
    status_code = 409


def check_impact(received, version, action):
    if not constant_time_compare(received.encode(), version.encode()):
        raise ConfirmationRequired(
            {
                "detail": "Saved work is affected. Review the change and confirm again."
                if version
                else "Saved work changed. Reload before trying again.",
                "action": action,
                "code": "confirmation_required" if version else "conflict",
                "version": version,
            }
        )
