"""Safe transactional helpers for outgoing account emails."""

import logging

from django.conf import settings
from django.core.mail import send_mail


logger = logging.getLogger(__name__)


def send_password_reset_email(*, user, reset_link, token_value):
    """Send the password-reset message without leaking delivery details.

    Delivery errors are logged with a generic message only: recipient addresses,
    reset links, and tokens must never appear in application logs. The caller
    always returns a generic response to prevent account enumeration.
    """
    message = (
        'Use the following link or token to reset your JobEntry password '
        f'(valid for 1 hour):\n\n{reset_link}\n\nToken: {token_value}\n'
    )

    try:
        send_mail(
            subject='JobEntry Password Reset Request',
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )
    except Exception:
        logger.warning('Password reset email delivery failed.')
        return False
    return True
