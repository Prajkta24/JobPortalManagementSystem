"""Foundation service layer for quarantined stored files.

This module manages pending quarantine metadata and controlled status
transitions. It deliberately does not connect to upload endpoints, perform
malware scanning, or promote files into permanent media storage.
"""

import hashlib
import hmac
import logging
import re
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath

from django.conf import settings
from django.core.files.base import File
from django.db import transaction
from django.utils import timezone

from .file_cleanup import schedule_stored_file_deletion
from .models import Company, Resume, StoredFile, User


logger = logging.getLogger(__name__)

__all__ = [
    'StoredFileServiceError',
    'InvalidStoredFileInputError',
    'StoredFileOwnerError',
    'QuarantineStorageError',
    'InvalidQuarantinePathError',
    'StoredFileNotFoundError',
    'StoredFileStateError',
    'StoredFilePromotionError',
    'StoredFileRegistrationError',
    'StoredFileRetryError',
    'ALLOWED_TRANSITIONS',
    'is_status_transition_allowed',
    'validate_owner_category',
    'get_quarantine_root',
    'generate_quarantine_name',
    'resolve_quarantine_path',
    'register_pending_stored_file',
    'mark_scanning',
    'mark_scan_failed',
    'mark_scan_rejected',
    'retry_failed_scan',
    'promote_clean_stored_file',
]


class StoredFileServiceError(Exception):
    """Base class for controlled stored-file service failures."""


class InvalidStoredFileInputError(StoredFileServiceError):
    """Raised when service input is invalid or contains unsupported data."""


class StoredFileOwnerError(StoredFileServiceError):
    """Raised when owner/category validation fails."""


class QuarantineStorageError(StoredFileServiceError):
    """Raised when quarantine storage is unavailable or fails safely."""


class InvalidQuarantinePathError(QuarantineStorageError):
    """Raised when a quarantine storage name escapes the quarantine root."""


class StoredFileNotFoundError(StoredFileServiceError):
    """Raised when a referenced stored-file record does not exist."""


class StoredFileStateError(StoredFileServiceError):
    """Raised when a requested status transition is not allowed."""


class StoredFilePromotionError(StoredFileServiceError):
    """Raised when verified clean promotion cannot be completed."""


class StoredFileRegistrationError(StoredFileServiceError):
    """Raised when a pending stored-file record cannot be registered."""


class StoredFileRetryError(StoredFileServiceError):
    """Raised when a failed scan cannot safely be retried."""


OWNER_MODEL_BY_CATEGORY = {
    StoredFile.CATEGORY_PROFILE_IMAGE: User,
    StoredFile.CATEGORY_COMPANY_LOGO: Company,
    StoredFile.CATEGORY_RESUME: Resume,
}

OWNER_FIELD_BY_CATEGORY = {
    StoredFile.CATEGORY_PROFILE_IMAGE: 'profile_owner',
    StoredFile.CATEGORY_COMPANY_LOGO: 'company_owner',
    StoredFile.CATEGORY_RESUME: 'resume_owner',
}

PERMANENT_DIR_BY_CATEGORY = {
    StoredFile.CATEGORY_PROFILE_IMAGE: 'profile_images',
    StoredFile.CATEGORY_COMPANY_LOGO: 'company_logos',
    StoredFile.CATEGORY_RESUME: 'resumes',
}

OWNER_FILE_FIELD_BY_CATEGORY = {
    StoredFile.CATEGORY_PROFILE_IMAGE: ('profile_image', ('profile_image', 'updated_at')),
    StoredFile.CATEGORY_COMPANY_LOGO: ('logo', ('logo', 'updated_at')),
    StoredFile.CATEGORY_RESUME: ('file_path', ('file_path',)),
}

ALLOWED_PROMOTION_EXTENSIONS_BY_CATEGORY = {
    StoredFile.CATEGORY_PROFILE_IMAGE: {
        'image/png': '.png',
        'image/jpeg': '.jpg',
        'image/webp': '.webp',
    },
    StoredFile.CATEGORY_COMPANY_LOGO: {
        'image/png': '.png',
        'image/jpeg': '.jpg',
        'image/webp': '.webp',
    },
    StoredFile.CATEGORY_RESUME: {
        'application/pdf': '.pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
    },
}

ALLOWED_TRANSITIONS = {
    StoredFile.STATUS_PENDING: frozenset({
        StoredFile.STATUS_SCANNING,
        StoredFile.STATUS_FAILED,
    }),
    StoredFile.STATUS_SCANNING: frozenset({
        StoredFile.STATUS_CLEAN,
        StoredFile.STATUS_REJECTED,
        StoredFile.STATUS_FAILED,
    }),
    StoredFile.STATUS_CLEAN: frozenset(),
    StoredFile.STATUS_REJECTED: frozenset(),
    StoredFile.STATUS_FAILED: frozenset({
        StoredFile.STATUS_PENDING,
    }),
}

_SAFE_SEGMENT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')
_SAFE_ERROR_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 _.-]{0,254}$')
_SHA256_RE = re.compile(r'^[0-9a-fA-F]{64}$')


def _safe_quarantine_ref():
    """Return a log-safe placeholder without exposing storage paths."""
    return '<quarantine-file>'


def _remove_quarantine_file(path):
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        logger.warning(
            'Failed to remove %s during stored-file cleanup.',
            _safe_quarantine_ref(),
        )


def get_quarantine_root():
    """Return the resolved private quarantine root or fail safely."""
    raw_root = getattr(settings, 'QUARANTINE_ROOT', None)
    if raw_root is None or not str(raw_root).strip():
        raise QuarantineStorageError('Quarantine storage is not configured.')

    try:
        root_input = Path(raw_root)
    except (OSError, TypeError, ValueError):
        raise QuarantineStorageError(
            'Quarantine storage is not configured correctly.'
        ) from None

    if not root_input.is_absolute():
        raise QuarantineStorageError(
            'Quarantine storage must use an absolute path.'
        )

    try:
        return root_input.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        raise QuarantineStorageError(
            'Quarantine storage path could not be resolved.'
        ) from None


def _split_quarantine_name(quarantine_name):
    if not isinstance(quarantine_name, str):
        raise InvalidQuarantinePathError('Invalid quarantine storage name.')

    if (
        not quarantine_name
        or quarantine_name != quarantine_name.strip()
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in quarantine_name)
        or '\\' in quarantine_name
        or quarantine_name.startswith('/')
    ):
        raise InvalidQuarantinePathError('Invalid quarantine storage name.')

    try:
        windows_path = PureWindowsPath(quarantine_name)
        posix_path = PurePosixPath(quarantine_name)
    except (TypeError, ValueError):
        raise InvalidQuarantinePathError('Invalid quarantine storage name.') from None

    if (
        windows_path.drive
        or windows_path.is_absolute()
        or posix_path.is_absolute()
    ):
        raise InvalidQuarantinePathError(
            'Quarantine storage name must be a relative path.'
        )

    parts = quarantine_name.split('/')
    if not parts or any(
        part in ('', '.', '..') or not _SAFE_SEGMENT_RE.fullmatch(part)
        for part in parts
    ):
        raise InvalidQuarantinePathError('Invalid quarantine storage name.')

    return parts


def resolve_quarantine_path(quarantine_name):
    """Resolve a safe quarantine name while enforcing root containment."""
    parts = _split_quarantine_name(quarantine_name)
    root = get_quarantine_root()

    try:
        candidate = root.joinpath(*parts).resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        raise InvalidQuarantinePathError(
            'Quarantine storage path could not be resolved.'
        ) from None

    if candidate == root or root not in candidate.parents:
        raise InvalidQuarantinePathError(
            'Quarantine storage path must remain inside the quarantine root.'
        )

    return candidate


def generate_quarantine_name(category):
    """Generate an unpredictable, relative, UUID-based quarantine name."""
    if category not in OWNER_MODEL_BY_CATEGORY:
        raise InvalidStoredFileInputError('Unsupported stored-file category.')

    return f'{category}/{uuid.uuid4().hex}'


def validate_owner_category(
    category,
    *,
    profile_owner=None,
    company_owner=None,
    resume_owner=None,
):
    """Validate category and exactly one correctly-typed saved owner."""
    if category not in OWNER_MODEL_BY_CATEGORY:
        raise InvalidStoredFileInputError('Unsupported stored-file category.')

    supplied_owners = [
        (StoredFile.CATEGORY_PROFILE_IMAGE, 'profile_owner', profile_owner),
        (StoredFile.CATEGORY_COMPANY_LOGO, 'company_owner', company_owner),
        (StoredFile.CATEGORY_RESUME, 'resume_owner', resume_owner),
    ]
    assigned = [item for item in supplied_owners if item[2] is not None]

    if len(assigned) != 1:
        raise StoredFileOwnerError(
            'A stored file must have exactly one owner.'
        )

    owner_category, _field_name, owner = assigned[0]
    if owner_category != category:
        raise StoredFileOwnerError(
            'Stored-file category does not match the supplied owner.'
        )

    expected_model = OWNER_MODEL_BY_CATEGORY[category]
    if not isinstance(owner, expected_model):
        raise StoredFileOwnerError(
            'Stored-file owner type does not match its category.'
        )

    if (
        getattr(owner, 'pk', None) is None
        or getattr(getattr(owner, '_state', None), 'adding', False)
    ):
        raise StoredFileOwnerError(
            'Stored-file owner must be a saved record.'
        )

    return owner


def _normalize_content_type(content_type):
    if content_type is None:
        return ''
    if not isinstance(content_type, str):
        raise InvalidStoredFileInputError('Invalid content type.')

    value = content_type.strip().lower()
    if not value:
        return ''

    if (
        len(value) > 100
        or any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in value)
        or value.count('/') != 1
        or any(not part for part in value.split('/'))
    ):
        raise InvalidStoredFileInputError('Invalid content type.')

    return value


def _normalize_scan_error(safe_error):
    if safe_error is None:
        return ''
    if not isinstance(safe_error, str):
        raise InvalidStoredFileInputError(
            'Scan error information must be a safe internal code.'
        )

    value = safe_error.strip()
    if not value:
        return ''

    if (
        len(value) > 255
        or '..' in value
        or not _SAFE_ERROR_RE.fullmatch(value)
    ):
        raise InvalidStoredFileInputError(
            'Scan error information must be a safe internal code.'
        )

    return value


def _normalize_scanner_metadata(value, field_name, max_length):
    if (
        not isinstance(value, str)
        or not value.strip()
        or value != value.strip()
        or len(value) > max_length
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise StoredFilePromotionError(
            f'Invalid trusted scanner metadata for {field_name}.'
        )
    return value


def register_pending_stored_file(
    category,
    *,
    file_bytes,
    content_type='',
    profile_owner=None,
    company_owner=None,
    resume_owner=None,
    is_legacy=False,
    **unexpected_metadata,
):
    """Write bytes to quarantine and register a pending StoredFile record."""
    if unexpected_metadata:
        raise InvalidStoredFileInputError(
            'Unsupported stored-file metadata supplied during registration.'
        )

    validate_owner_category(
        category,
        profile_owner=profile_owner,
        company_owner=company_owner,
        resume_owner=resume_owner,
    )

    if not isinstance(is_legacy, bool):
        raise InvalidStoredFileInputError('Legacy indicator must be boolean.')

    if not isinstance(file_bytes, (bytes, bytearray, memoryview)):
        raise InvalidStoredFileInputError('File content must be bytes.')

    data = bytes(file_bytes)
    if not data:
        raise InvalidStoredFileInputError('Stored-file content is required.')

    normalized_content_type = _normalize_content_type(content_type)
    quarantine_name = generate_quarantine_name(category)
    quarantine_path = resolve_quarantine_path(quarantine_name)
    quarantine_root = get_quarantine_root()

    try:
        quarantine_path.parent.mkdir(parents=True, exist_ok=True)
        resolved_parent = quarantine_path.parent.resolve(strict=False)
    except OSError:
        raise QuarantineStorageError(
            'Quarantine storage is unavailable.'
        ) from None

    if resolved_parent != quarantine_root and quarantine_root not in resolved_parent.parents:
        raise InvalidQuarantinePathError(
            'Quarantine storage path must remain inside the quarantine root.'
        )

    file_created = False
    try:
        with quarantine_path.open('xb') as handle:
            file_created = True
            handle.write(data)
    except FileExistsError:
        raise QuarantineStorageError(
            'Quarantine storage could not allocate a unique file.'
        ) from None
    except OSError:
        if file_created:
            _remove_quarantine_file(quarantine_path)
        raise QuarantineStorageError(
            'Quarantine file could not be written.'
        ) from None

    owner_kwargs = {
        'profile_owner': (
            profile_owner
            if category == StoredFile.CATEGORY_PROFILE_IMAGE
            else None
        ),
        'company_owner': (
            company_owner
            if category == StoredFile.CATEGORY_COMPANY_LOGO
            else None
        ),
        'resume_owner': (
            resume_owner
            if category == StoredFile.CATEGORY_RESUME
            else None
        ),
    }

    try:
        return StoredFile.objects.create(
            category=category,
            **owner_kwargs,
            is_current=False,
            quarantine_name=quarantine_name,
            permanent_name='',
            status=StoredFile.STATUS_PENDING,
            sha256='',
            size_bytes=len(data),
            content_type=normalized_content_type,
            scan_engine='',
            signature_version='',
            scan_attempted_at=None,
            scan_started_at=None,
            scanned_at=None,
            promoted_at=None,
            scan_error='',
            is_legacy=is_legacy,
        )
    except Exception:
        if file_created:
            _remove_quarantine_file(quarantine_path)
        raise StoredFileRegistrationError(
            'Pending stored file could not be registered.'
        ) from None


def is_status_transition_allowed(current_status, new_status):
    return new_status in ALLOWED_TRANSITIONS.get(current_status, frozenset())


def _locked_stored_file(stored_file):
    if not isinstance(stored_file, StoredFile) or stored_file.pk is None:
        raise InvalidStoredFileInputError(
            'A saved stored-file record is required.'
        )

    try:
        return StoredFile.objects.select_for_update().get(pk=stored_file.pk)
    except StoredFile.DoesNotExist:
        raise StoredFileNotFoundError(
            'Stored-file record was not found.'
        ) from None


def _apply_transition(locked_file, new_status, *, allow_clean=False, field_updates=None):
    if not is_status_transition_allowed(locked_file.status, new_status):
        raise StoredFileStateError(
            'Stored-file status transition is not allowed.'
        )

    if new_status == StoredFile.STATUS_CLEAN and not allow_clean:
        raise StoredFilePromotionError(
            'Stored file cannot become clean without verified promotion.'
        )

    updates = {'status': new_status}
    if field_updates:
        updates.update(field_updates)

    for field_name, value in updates.items():
        setattr(locked_file, field_name, value)

    save_fields = list(updates.keys())
    if 'updated_at' not in save_fields:
        save_fields.append('updated_at')
    locked_file.save(update_fields=save_fields)
    return locked_file


def mark_scanning(stored_file):
    """Transition pending -> scanning."""
    with transaction.atomic():
        locked_file = _locked_stored_file(stored_file)
        now = timezone.now()
        return _apply_transition(
            locked_file,
            StoredFile.STATUS_SCANNING,
            field_updates={
                'scan_attempted_at': now,
                'scan_started_at': now,
                'scan_error': '',
            },
        )


def mark_scan_failed(stored_file, safe_error=''):
    """Transition pending/scanning -> failed with redacted error info."""
    normalized_error = _normalize_scan_error(safe_error)
    with transaction.atomic():
        locked_file = _locked_stored_file(stored_file)
        return _apply_transition(
            locked_file,
            StoredFile.STATUS_FAILED,
            field_updates={'scan_error': normalized_error},
        )


def mark_scan_rejected(stored_file, safe_error=''):
    """Transition scanning -> rejected with redacted error info."""
    normalized_error = _normalize_scan_error(safe_error)
    with transaction.atomic():
        locked_file = _locked_stored_file(stored_file)
        return _apply_transition(
            locked_file,
            StoredFile.STATUS_REJECTED,
            field_updates={
                'scan_error': normalized_error,
                'scanned_at': timezone.now(),
            },
        )


def retry_failed_scan(stored_file):
    """Controlled failed -> pending retry when quarantine bytes still exist."""
    with transaction.atomic():
        locked_file = _locked_stored_file(stored_file)

        if not is_status_transition_allowed(
            locked_file.status,
            StoredFile.STATUS_PENDING,
        ):
            raise StoredFileStateError(
                'Stored-file status transition is not allowed.'
            )

        if locked_file.is_current or locked_file.permanent_name:
            raise StoredFileRetryError(
                'Promoted stored files cannot be retried.'
            )

        if not locked_file.quarantine_name:
            raise StoredFileRetryError(
                'Quarantine file is unavailable for retry.'
            )

        try:
            quarantine_path = resolve_quarantine_path(locked_file.quarantine_name)
            quarantine_exists = quarantine_path.is_file()
        except (StoredFileServiceError, OSError):
            raise StoredFileRetryError(
                'Quarantine file is unavailable for retry.'
            ) from None

        if not quarantine_exists:
            raise StoredFileRetryError(
                'Quarantine file is unavailable for retry.'
            )

        return _apply_transition(
            locked_file,
            StoredFile.STATUS_PENDING,
            field_updates={
                'sha256': '',
                'scan_engine': '',
                'signature_version': '',
                'scan_attempted_at': None,
                'scan_started_at': None,
                'scanned_at': None,
                'scan_error': '',
            },
        )


def _sha256_file(path):
    digest = hashlib.sha256()
    total_size = 0
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            total_size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), total_size


def _complete_verified_clean_scan(
    stored_file,
    *,
    verified_sha256,
    scan_engine,
    signature_version,
):
    """Internal trusted-scanner hook for scanning -> clean.

    This is deliberately not part of the public API. It verifies the exact
    quarantined file hash and size, records scanner metadata, and does not copy
    the file into permanent media storage.
    """
    if not isinstance(verified_sha256, str) or not _SHA256_RE.fullmatch(verified_sha256):
        raise StoredFilePromotionError('Verified file digest is invalid.')

    normalized_hash = verified_sha256.lower()
    normalized_engine = _normalize_scanner_metadata(
        scan_engine,
        'scan_engine',
        64,
    )
    normalized_signature = _normalize_scanner_metadata(
        signature_version,
        'signature_version',
        128,
    )

    with transaction.atomic():
        locked_file = _locked_stored_file(stored_file)

        if not is_status_transition_allowed(locked_file.status, StoredFile.STATUS_CLEAN):
            raise StoredFileStateError(
                'Stored-file status transition is not allowed.'
            )

        if not locked_file.quarantine_name:
            raise StoredFilePromotionError(
                'Quarantine file is unavailable for verification.'
            )

        try:
            quarantine_path = resolve_quarantine_path(locked_file.quarantine_name)
            if not quarantine_path.is_file():
                raise StoredFilePromotionError(
                    'Quarantine file is unavailable for verification.'
                )
            actual_hash, actual_size = _sha256_file(quarantine_path)
        except StoredFilePromotionError:
            raise
        except (StoredFileServiceError, OSError):
            raise StoredFilePromotionError(
                'Quarantine file could not be verified.'
            ) from None

        if (
            locked_file.size_bytes is not None
            and actual_size != locked_file.size_bytes
        ):
            raise StoredFilePromotionError(
                'Quarantine file size does not match registration metadata.'
            )

        if not hmac.compare_digest(actual_hash, normalized_hash):
            raise StoredFilePromotionError(
                'Verified file digest does not match the quarantined file.'
            )

        return _apply_transition(
            locked_file,
            StoredFile.STATUS_CLEAN,
            allow_clean=True,
            field_updates={
                'sha256': actual_hash,
                'scan_engine': normalized_engine,
                'signature_version': normalized_signature,
                'scanned_at': timezone.now(),
                'scan_error': '',
            },
        )


def _sha256_storage_file(storage, name):
    digest = hashlib.sha256()
    total_size = 0
    with storage.open(name, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            total_size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), total_size


def _delete_new_permanent_file(storage, name):
    if not storage or not name:
        return
    try:
        if storage.exists(name):
            storage.delete(name)
    except Exception:
        logger.warning('Failed to remove <permanent-file> after promotion failure.')


def promote_clean_stored_file(stored_file):
    """Promote a verified clean StoredFile from quarantine into MEDIA_ROOT."""
    if not isinstance(stored_file, StoredFile) or stored_file.pk is None:
        raise InvalidStoredFileInputError('A saved stored-file record is required.')

    with transaction.atomic():
        locked_file = _locked_stored_file(stored_file)

        if (
            locked_file.is_current
            or locked_file.permanent_name
            or locked_file.promoted_at is not None
        ):
            raise StoredFilePromotionError(
                'Stored file has already been promoted.'
            )

        if locked_file.status != StoredFile.STATUS_CLEAN:
            raise StoredFilePromotionError(
                'Only clean stored files can be promoted.'
            )

        if (
            not isinstance(locked_file.sha256, str)
            or not _SHA256_RE.fullmatch(locked_file.sha256)
            or locked_file.size_bytes is None
            or locked_file.size_bytes <= 0
        ):
            raise StoredFilePromotionError(
                'Clean stored file is missing verified hash or size metadata.'
            )

        category = locked_file.category
        if category not in PERMANENT_DIR_BY_CATEGORY:
            raise StoredFilePromotionError('Unsupported stored-file category.')

        allowed_types = ALLOWED_PROMOTION_EXTENSIONS_BY_CATEGORY[category]
        normalized_type = (locked_file.content_type or '').strip().lower()
        extension = allowed_types.get(normalized_type)
        if not extension:
            raise StoredFilePromotionError(
                'Stored file content type is not valid for promotion.'
            )

        owner = validate_owner_category(
            category,
            profile_owner=locked_file.profile_owner,
            company_owner=locked_file.company_owner,
            resume_owner=locked_file.resume_owner,
        )
        locked_owner = owner.__class__.objects.select_for_update().get(pk=owner.pk)

        if not locked_file.quarantine_name:
            raise StoredFilePromotionError(
                'Quarantine file is unavailable for promotion.'
            )

        quarantine_path = resolve_quarantine_path(locked_file.quarantine_name)
        try:
            if not quarantine_path.is_file():
                raise StoredFilePromotionError(
                    'Quarantine file is unavailable for promotion.'
                )
            quarantine_hash, quarantine_size = _sha256_file(quarantine_path)
        except StoredFilePromotionError:
            raise
        except OSError:
            raise StoredFilePromotionError(
                'Quarantine file could not be read for promotion.'
            ) from None

        expected_hash = locked_file.sha256.lower()
        if (
            quarantine_size != locked_file.size_bytes
            or not hmac.compare_digest(quarantine_hash, expected_hash)
        ):
            raise StoredFilePromotionError(
                'Quarantine file integrity verification failed before promotion.'
            )

        owner_field_name, owner_update_fields = OWNER_FILE_FIELD_BY_CATEGORY[category]
        old_field = getattr(locked_owner, owner_field_name)
        old_name = old_field.name if old_field else ''
        old_storage = old_field.storage if old_field else None
        target_storage = old_field.storage

        permanent_dir = PERMANENT_DIR_BY_CATEGORY[category]
        permanent_name = f'{permanent_dir}/{uuid.uuid4().hex}{extension}'
        try:
            already_exists = target_storage.exists(permanent_name)
        except Exception:
            raise StoredFilePromotionError(
                'Permanent storage is unavailable for promotion.'
            ) from None

        if already_exists:
            raise StoredFilePromotionError(
                'Permanent storage could not allocate a unique file.'
            )

        saved_name = None
        try:
            with quarantine_path.open('rb') as handle:
                saved_name = target_storage.save(
                    permanent_name,
                    File(handle, name=permanent_name),
                )

            if saved_name != permanent_name:
                raise StoredFilePromotionError(
                    'Permanent storage path mismatch during promotion.'
                )

            perm_hash, perm_size = _sha256_storage_file(target_storage, saved_name)
            if (
                perm_size != locked_file.size_bytes
                or not hmac.compare_digest(perm_hash, expected_hash)
            ):
                raise StoredFilePromotionError(
                    'Promoted file integrity verification failed.'
                )

            setattr(locked_owner, owner_field_name, saved_name)
            locked_owner.save(update_fields=list(owner_update_fields))

            now = timezone.now()
            owner_sf_field = OWNER_FIELD_BY_CATEGORY[category]
            StoredFile.objects.filter(
                **{
                    owner_sf_field: locked_owner,
                    'category': category,
                    'is_current': True,
                }
            ).exclude(pk=locked_file.pk).update(
                is_current=False,
                updated_at=now,
            )

            locked_file.permanent_name = saved_name
            locked_file.is_current = True
            locked_file.promoted_at = now
            locked_file.save(
                update_fields=['permanent_name', 'is_current', 'promoted_at', 'updated_at']
            )
        except StoredFileServiceError:
            _delete_new_permanent_file(target_storage, saved_name or permanent_name)
            raise
        except Exception:
            _delete_new_permanent_file(target_storage, saved_name or permanent_name)
            logger.warning('Unexpected error during <permanent-file> promotion.')
            raise StoredFilePromotionError(
                'Stored file promotion failed.'
            ) from None

        transaction.on_commit(lambda: _remove_quarantine_file(quarantine_path))
        if old_name and old_name != saved_name:
            schedule_stored_file_deletion(old_storage, old_name)

        return locked_file
