import logging
from unittest.mock import Mock

from django.test import TestCase

from .file_cleanup import _delete_stored_file_if_unreferenced


class StoredFileCleanupTests(TestCase):
    def test_cleanup_deletes_unreferenced_file(self):
        storage = Mock()
        storage.exists.return_value = True

        _delete_stored_file_if_unreferenced(storage, "profile_images/unused.png")

        storage.exists.assert_called_once_with("profile_images/unused.png")
        storage.delete.assert_called_once_with("profile_images/unused.png")

    def test_cleanup_failure_log_is_redacted(self):
        storage = Mock()
        storage.exists.return_value = True
        storage.delete.side_effect = OSError(
            "denied for profile_images/secret-user-file.png"
        )

        with self.assertLogs("api.file_cleanup", level=logging.WARNING) as logs:
            _delete_stored_file_if_unreferenced(
                storage, "profile_images/secret-user-file.png"
            )

        joined = "\n".join(logs.output)
        self.assertIn("Failed to delete an unreferenced stored file.", joined)
        self.assertNotIn("secret-user-file.png", joined)
        self.assertNotIn("profile_images", joined)
        self.assertNotIn("denied", joined)

    def test_cleanup_skips_referenced_file(self):
        storage = Mock()
        storage.exists.return_value = True
        from .models import StoredFile

        StoredFile.objects.create(
            category=StoredFile.CATEGORY_PROFILE_IMAGE,
            status=StoredFile.STATUS_CLEAN,
            is_current=True,
            permanent_name="profile_images/referenced.png",
        )

        _delete_stored_file_if_unreferenced(
            storage, "profile_images/referenced.png"
        )

        storage.delete.assert_not_called()
