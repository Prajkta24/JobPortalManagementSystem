import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.test import TestCase, override_settings

from .file_scanner import DeterministicTestScanner, scan_stored_file
from .models import Company, JobSeeker, Resume, StoredFile
from .stored_file_service import (
    InvalidQuarantinePathError,
    InvalidStoredFileInputError,
    StoredFileOwnerError,
    StoredFilePromotionError,
    promote_clean_stored_file,
    register_pending_stored_file,
    resolve_quarantine_path,
)


User = get_user_model()


class StoredFilePromotionTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.quarantine_root = Path(self.temp_dir.name) / 'quarantine'
        self.media_root = Path(self.temp_dir.name) / 'media'
        self.media_root.mkdir(parents=True, exist_ok=True)
        self.override = override_settings(
            QUARANTINE_ROOT=self.quarantine_root,
            MEDIA_ROOT=self.media_root,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.user = User.objects.create_user(
            email='promo_user@example.com',
            username='promo_user',
            password='StrongPassword123!',
            role=User.ROLE_JOB_SEEKER,
        )
        self.seeker = JobSeeker.objects.create(user=self.user)
        self.company = Company.objects.create(company_name='Promo Corp')
        self.resume = Resume.objects.create(
            seeker=self.seeker,
            resume_title='Promo Resume',
            file_path='',
        )

    def _register_and_scan(self, category, payload, content_type, **owner_kwargs):
        pending = register_pending_stored_file(
            category,
            file_bytes=payload,
            content_type=content_type,
            **owner_kwargs,
        )
        return scan_stored_file(pending, DeterministicTestScanner())

    def test_successful_promotion_for_all_three_categories(self):
        cases = [
            (
                StoredFile.CATEGORY_PROFILE_IMAGE,
                b'\x89PNG\r\n\x1a\nprofile-bytes',
                'image/png',
                {'profile_owner': self.user},
                self.user,
                'profile_image',
                'profile_images/',
                '.png',
            ),
            (
                StoredFile.CATEGORY_COMPANY_LOGO,
                b'RIFF\x00\x00\x00\x00WEBPVP8 logo-bytes',
                'image/webp',
                {'company_owner': self.company},
                self.company,
                'logo',
                'company_logos/',
                '.webp',
            ),
            (
                StoredFile.CATEGORY_RESUME,
                b'%PDF-1.4\n%resume-bytes\n',
                'application/pdf',
                {'resume_owner': self.resume},
                self.resume,
                'file_path',
                'resumes/',
                '.pdf',
            ),
        ]

        for (
            category,
            payload,
            content_type,
            owner_kwargs,
            owner_obj,
            field_name,
            expected_prefix,
            expected_ext,
        ) in cases:
            with self.subTest(category=category):
                clean_file = self._register_and_scan(
                    category,
                    payload,
                    content_type,
                    **owner_kwargs,
                )
                quarantine_path = resolve_quarantine_path(clean_file.quarantine_name)

                with self.captureOnCommitCallbacks(execute=True):
                    promoted = promote_clean_stored_file(clean_file)

                owner_obj.refresh_from_db()
                owner_field = getattr(owner_obj, field_name)
                self.assertTrue(promoted.is_current)
                self.assertIsNotNone(promoted.promoted_at)
                self.assertEqual(promoted.status, StoredFile.STATUS_CLEAN)
                self.assertTrue(promoted.permanent_name.startswith(expected_prefix))
                self.assertTrue(promoted.permanent_name.endswith(expected_ext))
                self.assertEqual(owner_field.name, promoted.permanent_name)

                perm_path = self.media_root / promoted.permanent_name
                self.assertTrue(perm_path.is_file())
                self.assertEqual(perm_path.read_bytes(), payload)
                self.assertEqual(
                    hashlib.sha256(perm_path.read_bytes()).hexdigest(),
                    promoted.sha256,
                )
                self.assertEqual(perm_path.stat().st_size, promoted.size_bytes)
                self.assertFalse(quarantine_path.exists())

    def test_replacement_preserves_old_file_until_commit_and_cleans_up_after_commit(self):
        first = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\nfirst-image',
            'image/png',
            profile_owner=self.user,
        )
        with self.captureOnCommitCallbacks(execute=True):
            first_promoted = promote_clean_stored_file(first)

        old_perm_path = self.media_root / first_promoted.permanent_name
        self.assertTrue(old_perm_path.is_file())

        second = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\nsecond-image',
            'image/png',
            profile_owner=self.user,
        )
        second_q_path = resolve_quarantine_path(second.quarantine_name)

        # Before commit callbacks execute, both old permanent file and new quarantine file remain.
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            second_promoted = promote_clean_stored_file(second)
            self.assertTrue(old_perm_path.is_file())
            self.assertTrue(second_q_path.is_file())
            self.assertTrue((self.media_root / second_promoted.permanent_name).is_file())

        first_promoted.refresh_from_db()
        self.user.refresh_from_db()
        self.assertFalse(first_promoted.is_current)
        self.assertTrue(second_promoted.is_current)
        self.assertEqual(self.user.profile_image.name, second_promoted.permanent_name)

        # Execute post-commit callbacks; now old permanent file and quarantine file are removed.
        for callback in callbacks:
            callback()

        self.assertFalse(old_perm_path.exists())
        self.assertFalse(second_q_path.exists())
        self.assertTrue((self.media_root / second_promoted.permanent_name).is_file())

    def test_copy_failure_preserves_previous_file_and_leaves_no_partial_file(self):
        first = self._register_and_scan(
            StoredFile.CATEGORY_COMPANY_LOGO,
            b'\x89PNG\r\n\x1a\nworking-logo',
            'image/png',
            company_owner=self.company,
        )
        with self.captureOnCommitCallbacks(execute=True):
            first_promoted = promote_clean_stored_file(first)

        second = self._register_and_scan(
            StoredFile.CATEGORY_COMPANY_LOGO,
            b'\x89PNG\r\n\x1a\nbroken-copy-logo',
            'image/png',
            company_owner=self.company,
        )
        storage = self.company.logo.storage

        with patch.object(storage, 'save', side_effect=OSError('disk full')):
            with self.assertRaises(StoredFilePromotionError):
                promote_clean_stored_file(second)

        first_promoted.refresh_from_db()
        second.refresh_from_db()
        self.company.refresh_from_db()
        self.assertTrue(first_promoted.is_current)
        self.assertFalse(second.is_current)
        self.assertEqual(second.permanent_name, '')
        self.assertIsNone(second.promoted_at)
        self.assertEqual(self.company.logo.name, first_promoted.permanent_name)
        self.assertTrue((self.media_root / first_promoted.permanent_name).is_file())
        self.assertEqual(len(list((self.media_root / 'company_logos').iterdir())), 1)

    def test_hash_and_size_mismatches_are_rejected_without_exposing_files(self):
        first = self._register_and_scan(
            StoredFile.CATEGORY_RESUME,
            b'%PDF-1.4\n%valid-old\n',
            'application/pdf',
            resume_owner=self.resume,
        )
        with self.captureOnCommitCallbacks(execute=True):
            first_promoted = promote_clean_stored_file(first)

        # 1. Quarantine hash mismatch before copy
        bad_q = self._register_and_scan(
            StoredFile.CATEGORY_RESUME,
            b'%PDF-1.4\n%good-bytes\n',
            'application/pdf',
            resume_owner=self.resume,
        )
        resolve_quarantine_path(bad_q.quarantine_name).write_bytes(b'%PDF-1.4\n%evil-bytes\n')
        with self.assertRaises(StoredFilePromotionError):
            promote_clean_stored_file(bad_q)

        # 2. Promoted permanent file hash mismatch after copy
        bad_perm_hash = self._register_and_scan(
            StoredFile.CATEGORY_RESUME,
            b'%PDF-1.4\n%hash-check\n',
            'application/pdf',
            resume_owner=self.resume,
        )
        with patch(
            'api.stored_file_service._sha256_storage_file',
            return_value=('f' * 64, bad_perm_hash.size_bytes),
        ):
            with self.assertRaises(StoredFilePromotionError):
                promote_clean_stored_file(bad_perm_hash)

        # 3. Promoted permanent file size mismatch after copy
        bad_perm_size = self._register_and_scan(
            StoredFile.CATEGORY_RESUME,
            b'%PDF-1.4\n%size-check\n',
            'application/pdf',
            resume_owner=self.resume,
        )
        with patch(
            'api.stored_file_service._sha256_storage_file',
            return_value=(bad_perm_size.sha256, bad_perm_size.size_bytes + 5),
        ):
            with self.assertRaises(StoredFilePromotionError):
                promote_clean_stored_file(bad_perm_size)

        self.resume.refresh_from_db()
        self.assertEqual(self.resume.file_path.name, first_promoted.permanent_name)
        self.assertEqual(len(list((self.media_root / 'resumes').iterdir())), 1)

    def test_database_save_failure_rolls_back_and_deletes_new_permanent_file(self):
        first = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\nstable-avatar',
            'image/png',
            profile_owner=self.user,
        )
        with self.captureOnCommitCallbacks(execute=True):
            first_promoted = promote_clean_stored_file(first)

        second = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\nnew-avatar',
            'image/png',
            profile_owner=self.user,
        )

        with patch.object(User, 'save', side_effect=DatabaseError('db write error')):
            with self.assertRaises(StoredFilePromotionError):
                promote_clean_stored_file(second)

        first_promoted.refresh_from_db()
        second.refresh_from_db()
        self.user.refresh_from_db()
        self.assertTrue(first_promoted.is_current)
        self.assertFalse(second.is_current)
        self.assertEqual(second.permanent_name, '')
        self.assertEqual(self.user.profile_image.name, first_promoted.permanent_name)
        self.assertEqual(len(list((self.media_root / 'profile_images').iterdir())), 1)

    def test_duplicate_and_concurrent_promotion_attempts_are_rejected(self):
        clean_file = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\nonce-only',
            'image/png',
            profile_owner=self.user,
        )
        with self.captureOnCommitCallbacks(execute=True):
            promote_clean_stored_file(clean_file)

        with self.assertRaises(StoredFilePromotionError):
            promote_clean_stored_file(clean_file)

        # Simulate a stale second worker holding an older non-current snapshot
        stale_snapshot = StoredFile(
            pk=clean_file.pk,
            category=clean_file.category,
            profile_owner=self.user,
            status=StoredFile.STATUS_CLEAN,
            is_current=False,
            permanent_name='',
        )
        with self.assertRaises(StoredFilePromotionError):
            promote_clean_stored_file(stale_snapshot)

    def test_missing_quarantine_file_non_clean_status_and_path_traversal_rejected(self):
        with self.assertRaises(InvalidStoredFileInputError):
            promote_clean_stored_file(None)

        pending = register_pending_stored_file(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            file_bytes=b'\x89PNG\r\n\x1a\npending',
            content_type='image/png',
            profile_owner=self.user,
        )
        with self.assertRaises(StoredFilePromotionError):
            promote_clean_stored_file(pending)

        missing_q = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\nmissing-q',
            'image/png',
            profile_owner=self.user,
        )
        resolve_quarantine_path(missing_q.quarantine_name).unlink()
        with self.assertRaises(StoredFilePromotionError):
            promote_clean_stored_file(missing_q)

        traversal = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\ntraversal',
            'image/png',
            profile_owner=self.user,
        )
        StoredFile.objects.filter(pk=traversal.pk).update(
            quarantine_name='../../outside/secret.png',
        )
        traversal.refresh_from_db()
        with self.assertRaises(InvalidQuarantinePathError):
            promote_clean_stored_file(traversal)

    def test_invalid_owner_or_content_type_rejected(self):
        bad_owner = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\nbad-owner',
            'image/png',
            profile_owner=self.user,
        )
        StoredFile.objects.filter(pk=bad_owner.pk).update(company_owner=self.company)
        bad_owner.refresh_from_db()
        with self.assertRaises(StoredFileOwnerError):
            promote_clean_stored_file(bad_owner)

        bad_mime = self._register_and_scan(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'\x89PNG\r\n\x1a\nbad-mime',
            'application/pdf',
            profile_owner=self.user,
        )
        with self.assertRaises(StoredFilePromotionError):
            promote_clean_stored_file(bad_mime)
