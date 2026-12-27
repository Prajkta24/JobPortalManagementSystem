"""Production settings fail-closed validation tests.

These tests load the real settings module in an isolated Python environment
variable context with temporary media/quarantine directories. Production mode
never loads the development ``backend/.env``, connects to a database, or writes
to the filesystem during settings import.
"""

import importlib.util
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase


SETTINGS_PATH = (
    Path(__file__).resolve().parent.parent / "config" / "settings.py"
)


class ProductionSettingsValidationTests(SimpleTestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        root = Path(self._temp.name)
        self.media_root = root / "media"
        self.quarantine_root = root / "quarantine"
        self.db_ssl_ca = root / "synthetic-test-ca.pem"
        self.media_root.mkdir()
        self.quarantine_root.mkdir()
        self.db_ssl_ca.write_text(
            "synthetic test-only CA placeholder; no database connection is made\n",
            encoding="ascii",
        )

        self.base_env = {
            "DJANGO_ENV": "production",
            "DJANGO_SECRET_KEY": "s" * 64,
            "DJANGO_DEBUG": "False",
            "DJANGO_ALLOWED_HOSTS": "api.jobentry.test",
            "CORS_ALLOWED_ORIGINS": "https://app.jobentry.test",
            "FRONTEND_URL": "https://app.jobentry.test",
            "DJANGO_MEDIA_ROOT": str(self.media_root),
            "DJANGO_QUARANTINE_ROOT": str(self.quarantine_root),
            "JOBENTRY_FILE_SCANNER_BACKEND": "clamav",
            "JOBENTRY_CLAMAV_COMMAND": "clamscan",
            "JOBENTRY_CLAMAV_TIMEOUT_SECONDS": "60",
            # Enable this only in the isolated validation fixture so SMTP
            # configuration checks exercise their intended production path.
            "JOBENTRY_PASSWORD_RESET_EMAIL_ENABLED": "True",
            "DJANGO_EMAIL_BACKEND": (
                "django.core.mail.backends.smtp.EmailBackend"
            ),
            "DJANGO_DEFAULT_FROM_EMAIL": "no-reply@jobentry.test",
            "DJANGO_EMAIL_HOST": "smtp.jobentry.test",
            "DJANGO_EMAIL_PORT": "587",
            "DJANGO_EMAIL_HOST_USER": "mailer",
            "DJANGO_EMAIL_HOST_PASSWORD": "synthetic-password",
            "DJANGO_EMAIL_USE_TLS": "True",
            "DJANGO_EMAIL_USE_SSL": "False",
            "DJANGO_EMAIL_TIMEOUT_SECONDS": "10",
            "DB_NAME": "jobentry",
            "DB_USER": "jobentry",
            "DB_PASSWORD": "synthetic-db-password",
            "DB_HOST": "db.jobentry.test",
            "DB_PORT": "3306",
            "DB_SSL_CA": str(self.db_ssl_ca),
        }

    def tearDown(self):
        self._temp.cleanup()

    def _load_settings(self, overrides=None, remove=()):
        env = dict(self.base_env)
        env.update(overrides or {})
        for key in remove:
            env.pop(key, None)

        # Only pass a synthetic environment: the production settings path does
        # not read backend/.env, and no real credentials are inherited.
        sanitized_env = {
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "PATH": os.environ.get("PATH", ""),
            "TEMP": os.environ.get("TEMP", self._temp.name),
            "TMP": os.environ.get("TMP", self._temp.name),
        }
        sanitized_env.update(env)
        spec = importlib.util.spec_from_file_location(
            "_jobentry_production_settings_probe", SETTINGS_PATH
        )
        module = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, sanitized_env, clear=True):
            spec.loader.exec_module(module)
        return module

    def test_valid_production_configuration_enforces_secure_transport(self):
        settings = self._load_settings()

        self.assertTrue(settings.IS_PRODUCTION)
        self.assertFalse(settings.DEBUG)
        self.assertTrue(settings.SECURE_SSL_REDIRECT)
        self.assertTrue(settings.SESSION_COOKIE_SECURE)
        self.assertTrue(settings.CSRF_COOKIE_SECURE)
        self.assertIsNone(settings.MEDIA_URL)
        self.assertIsNone(settings.QUARANTINE_URL)
        self.assertEqual(settings.FILE_SCANNER_BACKEND, "clamav")
        self.assertEqual(settings.EMAIL_BACKEND, (
            "django.core.mail.backends.smtp.EmailBackend"
        ))
        self.assertEqual(settings.EMAIL_HOST, "smtp.jobentry.test")
        self.assertEqual(settings.EMAIL_PORT, 587)
        self.assertTrue(settings.EMAIL_USE_TLS)
        self.assertFalse(settings.EMAIL_USE_SSL)
        self.assertEqual(settings.EMAIL_TIMEOUT, 10.0)
        self.assertEqual(
            Path(settings.MEDIA_ROOT), self.media_root.resolve()
        )
        self.assertEqual(
            Path(settings.QUARANTINE_ROOT), self.quarantine_root.resolve()
        )
        self.assertEqual(
            settings.DATABASES["default"]["OPTIONS"]["ssl_ca"],
            str(self.db_ssl_ca),
        )
        self.assertTrue(
            settings.DATABASES["default"]["OPTIONS"]["ssl_verify_cert"]
        )
        self.assertTrue(
            settings.DATABASES["default"]["OPTIONS"]["ssl_verify_identity"]
        )

    def test_production_requires_database_tls_ca(self):
        with self.assertRaisesRegex(RuntimeError, "DB_SSL_CA"):
            self._load_settings(remove=("DB_SSL_CA",))

    def test_limited_demo_defaults_keep_uploads_and_reset_email_disabled(self):
        settings = self._load_settings(
            remove=(
                "JOBENTRY_UPLOADS_ENABLED",
                "JOBENTRY_PASSWORD_RESET_EMAIL_ENABLED",
            )
        )

        self.assertFalse(settings.UPLOADS_ENABLED)
        self.assertFalse(settings.PASSWORD_RESET_EMAIL_ENABLED)

    def test_production_requires_clamav_scanner_backend(self):
        for backend in ("disabled", "unknown", ""):
            with self.subTest(backend=backend):
                with self.assertRaisesRegex(RuntimeError, "clamav"):
                    self._load_settings(
                        {"JOBENTRY_FILE_SCANNER_BACKEND": backend}
                    )

    def test_production_rejects_invalid_clamav_command_and_timeout(self):
        cases = [
            {"JOBENTRY_CLAMAV_COMMAND": ""},
            {"JOBENTRY_CLAMAV_COMMAND": "clamscan\n--bad"},
            {"JOBENTRY_CLAMAV_TIMEOUT_SECONDS": "0"},
            {"JOBENTRY_CLAMAV_TIMEOUT_SECONDS": "-1"},
            {"JOBENTRY_CLAMAV_TIMEOUT_SECONDS": "not-a-number"},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(RuntimeError):
                    self._load_settings(overrides)

    def test_production_rejects_ephemeral_email_backends(self):
        for backend in (
            "django.core.mail.backends.console.EmailBackend",
            "django.core.mail.backends.locmem.EmailBackend",
            "django.core.mail.backends.dummy.EmailBackend",
            "django.core.mail.backends.filebased.EmailBackend",
        ):
            with self.subTest(backend=backend):
                with self.assertRaisesRegex(
                    RuntimeError, "real delivery backend"
                ):
                    self._load_settings(
                        {"DJANGO_EMAIL_BACKEND": backend}
                    )

    def test_production_requires_explicit_smtp_host(self):
        with self.assertRaisesRegex(RuntimeError, "DJANGO_EMAIL_HOST"):
            self._load_settings(remove=("DJANGO_EMAIL_HOST",))

        for host in ("bad host", "smtp@example", "http://smtp"):
            with self.subTest(host=host):
                with self.assertRaises(RuntimeError):
                    self._load_settings({"DJANGO_EMAIL_HOST": host})

    def test_production_rejects_invalid_smtp_configuration(self):
        cases = [
            {"DJANGO_EMAIL_PORT": "0"},
            {"DJANGO_EMAIL_PORT": "65536"},
            {"DJANGO_EMAIL_PORT": "smtp"},
            {"DJANGO_EMAIL_TIMEOUT_SECONDS": "0"},
            {"DJANGO_EMAIL_TIMEOUT_SECONDS": "-5"},
            {"DJANGO_EMAIL_TIMEOUT_SECONDS": "soon"},
            {"DJANGO_EMAIL_USE_TLS": "True", "DJANGO_EMAIL_USE_SSL": "True"},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(RuntimeError):
                    self._load_settings(overrides)

    def test_production_rejects_undeliverable_sender_addresses(self):
        for sender in (
            "",
            "not-an-address",
            "no-reply@jobentry.local",
            "no-reply@jobentry.example",
            "no reply@jobentry.test",
        ):
            with self.subTest(sender=sender):
                with self.assertRaisesRegex(
                    RuntimeError, "DJANGO_DEFAULT_FROM_EMAIL"
                ):
                    self._load_settings(
                        {"DJANGO_DEFAULT_FROM_EMAIL": sender}
                    )

    def test_production_requires_persistent_separate_storage_roots(self):
        relative_media = {"DJANGO_MEDIA_ROOT": "relative/media"}
        missing_media = {
            "DJANGO_MEDIA_ROOT": str(
                Path(self._temp.name) / "does-not-exist"
            )
        }
        static_media = {
            "DJANGO_MEDIA_ROOT": str(
                SETTINGS_PATH.parent.parent / "staticfiles" / "probe-media"
            )
        }
        media_as_quarantine = {
            "DJANGO_QUARANTINE_ROOT": str(self.media_root)
        }
        static_as_quarantine = {
            "DJANGO_QUARANTINE_ROOT": str(
                SETTINGS_PATH.parent.parent / "staticfiles" / "probe-quarantine"
            )
        }
        cases = [
            relative_media,
            missing_media,
            static_media,
            media_as_quarantine,
            static_as_quarantine,
            {},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                remove = (
                    ("DJANGO_QUARANTINE_ROOT",) if not overrides else ()
                )
                with self.assertRaises(RuntimeError):
                    self._load_settings(overrides, remove=remove)

    def test_production_rejects_insecure_frontend_and_missing_hosts(self):
        cases = [
            ({"FRONTEND_URL": "http://app.jobentry.test"}, ()),
            ({"FRONTEND_URL": "https://localhost:5000"}, ()),
            ({"FRONTEND_URL": "https://127.0.0.1"}, ()),
            ({"FRONTEND_URL": ""}, ()),
            ({}, ("FRONTEND_URL",)),
            ({"DJANGO_ALLOWED_HOSTS": ""}, ()),
            ({"CORS_ALLOWED_ORIGINS": ""}, ()),
            ({"DJANGO_DEBUG": "True"}, ()),
            ({"DJANGO_DEBUG": "maybe"}, ()),
            ({"DJANGO_SECRET_KEY": "short"}, ()),
            ({"DJANGO_SECRET_KEY": "change-me-" + "s" * 60}, ()),
        ]
        for overrides, remove in cases:
            with self.subTest(overrides=overrides, remove=remove):
                with self.assertRaises(RuntimeError):
                    self._load_settings(overrides, remove=remove)
