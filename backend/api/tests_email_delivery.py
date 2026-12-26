import logging

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings

from .email_delivery import send_password_reset_email


User = get_user_model()


class PasswordResetEmailDeliveryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='email-seeker',
            email='email-seeker@example.test',
            password='EmailPass123!',
            full_name='Email Seeker',
            role=User.ROLE_JOB_SEEKER,
        )

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        DEFAULT_FROM_EMAIL='no-reply@jobentry.test',
        FRONTEND_URL='https://app.jobentry.test',
    )
    def test_password_reset_email_is_delivered_with_expected_link(self):
        result = send_password_reset_email(
            user=self.user,
            reset_link='https://app.jobentry.test/forgot-password?token=raw-token',
            token_value='raw-token',
        )

        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.user.email])
        self.assertEqual(message.from_email, 'no-reply@jobentry.test')
        self.assertIn('https://app.jobentry.test/forgot-password?token=raw-token', message.body)
        self.assertIn('Token: raw-token', message.body)

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
    )
    def test_delivery_failure_is_logged_without_token_or_address(self):
        from unittest.mock import patch

        with patch(
            'api.email_delivery.send_mail',
            side_effect=OSError('smtp unavailable for email-seeker@example.test'),
        ):
            with self.assertLogs('api.email_delivery', level=logging.WARNING) as logs:
                result = send_password_reset_email(
                    user=self.user,
                    reset_link='https://app.jobentry.test/forgot-password?token=raw-secret',
                    token_value='raw-secret',
                )

        self.assertFalse(result)
        joined = '\n'.join(logs.output)
        self.assertIn('Password reset email delivery failed.', joined)
        self.assertNotIn('raw-secret', joined)
        self.assertNotIn(self.user.email, joined)
        self.assertNotIn('smtp unavailable', joined)

    def test_forgot_password_still_returns_generic_response_when_send_fails(self):
        from unittest.mock import patch

        with override_settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
        ):
            with patch(
                'api.email_delivery.send_mail',
                side_effect=OSError('smtp unavailable'),
            ):
                with self.assertLogs('api.email_delivery', level=logging.WARNING):
                    response = self.client.post(
                        '/api/auth/forgot-password/',
                        {'email': self.user.email},
                        format='json',
                    )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('smtp', str(response.data).lower())
        from .models import PasswordResetToken

        self.assertTrue(
            PasswordResetToken.objects.filter(user=self.user, is_used=False).exists()
        )
