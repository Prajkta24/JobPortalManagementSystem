"""Safe discovery and pending registration for legacy media files.

This module never promotes or marks legacy files clean. It reads legacy media
references, validates candidates, and registers only safe pending StoredFile
records backed by private quarantine copies.
"""

import hashlib
import hmac
import logging
import os
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath, PureWindowsPath

from django.core.files.storage import default_storage
from django.db import transaction

from .file_validation import (
    validate_docx_content,
    validate_image_content,
    validate_pdf_content,
)
from .models import Company, Resume, StoredFile, User
from .serializers import (
    ALLOWED_IMAGE_EXTENSIONS,
    ALLOWED_RESUME_EXTENSIONS,
    CANONICAL_UPLOAD_CONTENT_TYPES,
    MAX_IMAGE_SIZE_BYTES,
    MAX_RESUME_SIZE_BYTES,
)
from .stored_file_service import (
    StoredFileServiceError,
    get_quarantine_root,
    register_pending_stored_file,
    resolve_quarantine_path,
)


logger = logging.getLogger(__name__)

CATEGORY_ORDER = (
    StoredFile.CATEGORY_PROFILE_IMAGE,
    StoredFile.CATEGORY_COMPANY_LOGO,
    StoredFile.CATEGORY_RESUME,
)

CATEGORY_CONFIG = {
    StoredFile.CATEGORY_PROFILE_IMAGE: {
        'model': User,
        'field_name': 'profile_image',
        'owner_field': 'profile_owner',
        'owner_kwarg': 'profile_owner',
        'prefix': 'profile_images',
        'label': 'Profile photos (User.profile_image)',
        'kind': 'image',
        'max_bytes': MAX_IMAGE_SIZE_BYTES,
    },
    StoredFile.CATEGORY_COMPANY_LOGO: {
        'model': Company,
        'field_name': 'logo',
        'owner_field': 'company_owner',
        'owner_kwarg': 'company_owner',
        'prefix': 'company_logos',
        'label': 'Company logos (Company.logo)',
        'kind': 'image',
        'max_bytes': MAX_IMAGE_SIZE_BYTES,
    },
    StoredFile.CATEGORY_RESUME: {
        'model': Resume,
        'field_name': 'file_path',
        'owner_field': 'resume_owner',
        'owner_kwarg': 'resume_owner',
        'prefix': 'resumes',
        'label': 'Resumes (Resume.file_path)',
        'kind': 'resume',
        'max_bytes': MAX_RESUME_SIZE_BYTES,
    },
}

OUTCOME_WOULD_REGISTER = 'would_register'
OUTCOME_REGISTERED = 'registered'
OUTCOME_ALREADY_REGISTERED = 'already_registered'
OUTCOME_EXISTING_CONFLICT = 'existing_conflict'
OUTCOME_MISSING_FILE = 'missing_file'
OUTCOME_UNREADABLE_FILE = 'unreadable_file'
OUTCOME_UNSUPPORTED_FORMAT = 'unsupported_format'
OUTCOME_INVALID_CONTENT = 'invalid_content'
OUTCOME_OVERSIZED = 'oversized'
OUTCOME_AMBIGUOUS_REFERENCE = 'ambiguous_reference'
OUTCOME_UNSAFE_REFERENCE = 'unsafe_reference'
OUTCOME_REGISTRATION_FAILED = 'registration_failed'

OUTCOME_ORDER = (
    OUTCOME_REGISTERED,
    OUTCOME_WOULD_REGISTER,
    OUTCOME_ALREADY_REGISTERED,
    OUTCOME_EXISTING_CONFLICT,
    OUTCOME_MISSING_FILE,
    OUTCOME_UNREADABLE_FILE,
    OUTCOME_UNSUPPORTED_FORMAT,
    OUTCOME_INVALID_CONTENT,
    OUTCOME_OVERSIZED,
    OUTCOME_AMBIGUOUS_REFERENCE,
    OUTCOME_UNSAFE_REFERENCE,
    OUTCOME_REGISTRATION_FAILED,
)


class LegacyMediaError(Exception):
    """Base exception for controlled legacy-media backfill failures."""


class LegacyMediaPreflightError(LegacyMediaError):
    """Raised when discovery/storage preflight cannot proceed safely."""


class LegacyMediaRegistrationError(LegacyMediaError):
    """Raised when a new legacy registration fails post-write verification."""


class _MissingLegacyFile(Exception):
    pass


class _UnreadableLegacyFile(Exception):
    pass


class _OversizedLegacyFile(Exception):
    pass


@dataclass(frozen=True)
class LegacyCandidate:
    category: str
    owner_pk: int
    raw_name: str
    normalized_name: str
    reference_id: str


@dataclass(frozen=True)
class LegacyEvent:
    category: str
    owner_pk: int
    reference_id: str
    outcome: str
    duplicate_content: bool = False


@dataclass(frozen=True)
class LegacyRegistrationResult:
    apply_changes: bool
    events: tuple

    @property
    def duplicate_content_count(self):
        return sum(1 for event in self.events if event.duplicate_content)


def _redact_reference(name):
    digest = hashlib.sha256(
        str(name).encode('utf-8', errors='replace')
    ).hexdigest()[:10]
    return f'<ref:{digest}>'


def _read_field_value(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    return getattr(value, 'name', '') or ''


def _normalize_reference(raw_name, expected_prefix):
    if not isinstance(raw_name, str) or not raw_name:
        return None, OUTCOME_UNSAFE_REFERENCE

    if raw_name != raw_name.strip():
        return None, OUTCOME_UNSAFE_REFERENCE

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_name):
        return None, OUTCOME_UNSAFE_REFERENCE

    normalized = raw_name.replace('\\', '/')
    while normalized.startswith('./'):
        normalized = normalized[2:]

    if not normalized or normalized.startswith('/') or ':' in normalized:
        return None, OUTCOME_UNSAFE_REFERENCE

    try:
        windows_path = PureWindowsPath(normalized)
        posix_path = PurePosixPath(normalized)
    except (TypeError, ValueError):
        return None, OUTCOME_UNSAFE_REFERENCE

    if (
        windows_path.drive
        or windows_path.is_absolute()
        or posix_path.is_absolute()
    ):
        return None, OUTCOME_UNSAFE_REFERENCE

    parts = normalized.split('/')
    if (
        len(parts) < 2
        or any(part in ('', '.', '..') for part in parts)
        or parts[0] != expected_prefix
    ):
        return None, OUTCOME_UNSAFE_REFERENCE

    if len(normalized) > 255:
        return None, OUTCOME_UNSAFE_REFERENCE

    return normalized, None


def _preflight_storage():
    try:
        location = getattr(default_storage, 'location', None)
    except Exception:
        raise LegacyMediaPreflightError(
            'Configured media storage location could not be determined.'
        ) from None

    if location is not None:
        root = Path(location)
        if not root.exists():
            raise LegacyMediaPreflightError(
                'Media storage root is missing or unavailable.'
            )
        if not root.is_dir():
            raise LegacyMediaPreflightError(
                'Media storage root is not a directory.'
            )
        if not os.access(root, os.R_OK | os.X_OK):
            raise LegacyMediaPreflightError(
                'Media storage root is not readable.'
            )

    try:
        get_quarantine_root()
    except StoredFileServiceError:
        raise LegacyMediaPreflightError(
            'Quarantine storage is not configured correctly.'
        ) from None


def _discover_candidates():
    candidates = []

    try:
        for category in CATEGORY_ORDER:
            config = CATEGORY_CONFIG[category]
            queryset = (
                config['model']._default_manager.order_by('pk')
                .values_list('pk', config['field_name'])
                .iterator()
            )

            for owner_pk, raw_value in queryset:
                raw_name = _read_field_value(raw_value)
                if not raw_name:
                    continue

                normalized, _error = _normalize_reference(
                    raw_name,
                    config['prefix'],
                )
                candidates.append(
                    LegacyCandidate(
                        category=category,
                        owner_pk=owner_pk,
                        raw_name=raw_name,
                        normalized_name=normalized or '',
                        reference_id=_redact_reference(raw_name),
                    )
                )
    except Exception:
        raise LegacyMediaPreflightError(
            'Legacy media references could not be read from the database.'
        ) from None

    return candidates


def _existing_state(category, owner_pk, source_name):
    config = CATEGORY_CONFIG[category]

    try:
        records = list(
            StoredFile.objects.filter(
                **{
                    f"{config['owner_field']}_id": owner_pk,
                    'category': category,
                }
            ).only(
                'is_legacy',
                'is_current',
                'status',
                'permanent_name',
            )
        )

        if any(record.is_legacy for record in records):
            return OUTCOME_ALREADY_REGISTERED

        if any(
            record.is_current or record.permanent_name == source_name
            for record in records
        ):
            return OUTCOME_EXISTING_CONFLICT

        if any(
            record.status in (
                StoredFile.STATUS_PENDING,
                StoredFile.STATUS_SCANNING,
            )
            for record in records
        ):
            return OUTCOME_EXISTING_CONFLICT

        if StoredFile.objects.filter(permanent_name=source_name).exists():
            return OUTCOME_EXISTING_CONFLICT
    except Exception:
        raise LegacyMediaPreflightError(
            'Existing stored-file records could not be checked.'
        ) from None

    return None


def _read_source_bytes(source_name, max_bytes):
    storage = default_storage

    try:
        exists = storage.exists(source_name)
    except Exception:
        raise _UnreadableLegacyFile() from None

    if not exists:
        raise _MissingLegacyFile()

    try:
        with storage.open(source_name, 'rb') as handle:
            data = handle.read(max_bytes + 1)
    except Exception:
        raise _UnreadableLegacyFile() from None

    if not isinstance(data, (bytes, bytearray)):
        raise _UnreadableLegacyFile()

    data = bytes(data)
    if len(data) > max_bytes:
        raise _OversizedLegacyFile()

    return data


def _validate_candidate_bytes(category, extension, data):
    config = CATEGORY_CONFIG[category]

    if config['kind'] == 'image':
        if extension not in ALLOWED_IMAGE_EXTENSIONS:
            return None, OUTCOME_UNSUPPORTED_FORMAT
        try:
            validate_image_content(data, extension)
        except Exception:
            return None, OUTCOME_INVALID_CONTENT
    else:
        if extension not in ALLOWED_RESUME_EXTENSIONS:
            return None, OUTCOME_UNSUPPORTED_FORMAT
        try:
            if extension == '.pdf':
                validate_pdf_content(data)
            else:
                validate_docx_content(data)
        except Exception:
            return None, OUTCOME_INVALID_CONTENT

    content_type = CANONICAL_UPLOAD_CONTENT_TYPES.get(extension)
    if not content_type:
        return None, OUTCOME_UNSUPPORTED_FORMAT

    return content_type, None


def _load_and_validate_candidate(candidate, extension):
    config = CATEGORY_CONFIG[candidate.category]

    if config['kind'] == 'image':
        if extension not in ALLOWED_IMAGE_EXTENSIONS:
            return None, None, OUTCOME_UNSUPPORTED_FORMAT
    elif extension not in ALLOWED_RESUME_EXTENSIONS:
        return None, None, OUTCOME_UNSUPPORTED_FORMAT

    try:
        data = _read_source_bytes(
            candidate.normalized_name,
            config['max_bytes'],
        )
    except _MissingLegacyFile:
        return None, None, OUTCOME_MISSING_FILE
    except _UnreadableLegacyFile:
        return None, None, OUTCOME_UNREADABLE_FILE
    except _OversizedLegacyFile:
        return None, None, OUTCOME_OVERSIZED
    except Exception:
        return None, None, OUTCOME_UNREADABLE_FILE

    if not data:
        return None, None, OUTCOME_INVALID_CONTENT

    content_type, error = _validate_candidate_bytes(
        candidate.category,
        extension,
        data,
    )
    if error:
        return None, None, error

    return data, content_type, None


def _sha256_path(path):
    digest = hashlib.sha256()
    total_size = 0

    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            total_size += len(chunk)
            digest.update(chunk)

    return digest.hexdigest(), total_size


def _verify_quarantine_copy(quarantine_name, *, expected_sha256, expected_size):
    try:
        path = resolve_quarantine_path(quarantine_name)
        if not path.is_file():
            raise LegacyMediaRegistrationError()
        actual_sha256, actual_size = _sha256_path(path)
    except LegacyMediaRegistrationError:
        raise
    except Exception:
        raise LegacyMediaRegistrationError() from None

    if (
        actual_size != expected_size
        or not hmac.compare_digest(actual_sha256, expected_sha256)
    ):
        raise LegacyMediaRegistrationError()


def _remove_quarantine_copy(quarantine_name, reference_id):
    if not quarantine_name:
        return

    try:
        path = resolve_quarantine_path(quarantine_name)
        path.unlink(missing_ok=True)
    except Exception:
        logger.warning(
            'Failed to clean up a newly created quarantine copy for %s.',
            reference_id,
        )


def _cleanup_failed_registration(record_pk, quarantine_name, reference_id):
    try:
        StoredFile.objects.filter(pk=record_pk).delete()
    except Exception:
        logger.warning(
            'Failed to remove a newly created StoredFile record for %s.',
            reference_id,
        )

    _remove_quarantine_copy(quarantine_name, reference_id)


def _register_candidate(candidate, data, content_type, digest):
    config = CATEGORY_CONFIG[candidate.category]
    record = None
    quarantine_name = ''

    try:
        with transaction.atomic():
            try:
                owner = (
                    config['model']._default_manager.select_for_update()
                    .get(pk=candidate.owner_pk)
                )
            except config['model'].DoesNotExist:
                return OUTCOME_EXISTING_CONFLICT

            state = _existing_state(
                candidate.category,
                candidate.owner_pk,
                candidate.normalized_name,
            )
            if state is not None:
                return state

            record = register_pending_stored_file(
                candidate.category,
                file_bytes=data,
                content_type=content_type,
                is_legacy=True,
                **{config['owner_kwarg']: owner},
            )
            quarantine_name = record.quarantine_name
            _verify_quarantine_copy(
                quarantine_name,
                expected_sha256=digest,
                expected_size=len(data),
            )
            return OUTCOME_REGISTERED
    except Exception:
        if record is not None:
            _cleanup_failed_registration(
                record.pk,
                quarantine_name,
                candidate.reference_id,
            )
        logger.warning(
            'Legacy media registration failed for %s (%s).',
            candidate.reference_id,
            candidate.category,
        )
        return OUTCOME_REGISTRATION_FAILED


def process_legacy_media(*, apply_changes=False):
    """Discover legacy media and optionally register pending copies."""
    _preflight_storage()
    candidates = _discover_candidates()

    name_counts = Counter(
        candidate.normalized_name
        for candidate in candidates
        if candidate.normalized_name
    )
    events_with_digests = []

    for candidate in candidates:
        digest = ''
        outcome = None

        if not candidate.normalized_name:
            outcome = OUTCOME_UNSAFE_REFERENCE
        elif name_counts[candidate.normalized_name] > 1:
            outcome = OUTCOME_AMBIGUOUS_REFERENCE
        else:
            existing = _existing_state(
                candidate.category,
                candidate.owner_pk,
                candidate.normalized_name,
            )
            if existing:
                outcome = existing
            else:
                extension = PurePosixPath(candidate.normalized_name).suffix.lower()
                data, content_type, error = _load_and_validate_candidate(
                    candidate,
                    extension,
                )
                if error:
                    outcome = error
                else:
                    digest = hashlib.sha256(data).hexdigest()
                    if not apply_changes:
                        outcome = OUTCOME_WOULD_REGISTER
                    else:
                        outcome = _register_candidate(
                            candidate,
                            data,
                            content_type,
                            digest,
                        )

        events_with_digests.append(
            (
                LegacyEvent(
                    category=candidate.category,
                    owner_pk=candidate.owner_pk,
                    reference_id=candidate.reference_id,
                    outcome=outcome,
                ),
                digest,
            )
        )

    digest_counts = Counter(
        digest
        for _event, digest in events_with_digests
        if digest
    )
    duplicate_digests = {
        digest
        for digest, count in digest_counts.items()
        if count > 1
    }

    events = tuple(
        replace(event, duplicate_content=bool(digest) and digest in duplicate_digests)
        for event, digest in events_with_digests
    )

    return LegacyRegistrationResult(
        apply_changes=apply_changes,
        events=events,
    )
