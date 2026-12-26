"""Safe HTTP responses for stored uploaded files.

Stored files are re-read and validated before being served. Response content
types and download names are derived from the validated file type rather than
from the original uploaded filename. All storage and validation failures are
converted into a generic ``StoredFileUnavailable`` error so views can return a
controlled 404 without exposing internal details.
"""

import io
from pathlib import Path

from django.http import FileResponse

from .file_validation import (
    InvalidFileContent,
    validate_docx_content,
    validate_image_content,
    validate_pdf_content,
)
from .models import Company, Resume, StoredFile, User


MAX_IMAGE_SERVING_BYTES = 2 * 1024 * 1024
MAX_RESUME_SERVING_BYTES = 5 * 1024 * 1024

IMAGE_CONTENT_TYPES = {
    '.png': ('image/png', '.png'),
    '.jpg': ('image/jpeg', '.jpg'),
    '.jpeg': ('image/jpeg', '.jpg'),
    '.webp': ('image/webp', '.webp'),
}

RESUME_CONTENT_TYPES = {
    '.pdf': (
        'application/pdf',
        '.pdf',
        validate_pdf_content,
    ),
    '.docx': (
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        '.docx',
        validate_docx_content,
    ),
}


class StoredFileUnavailable(Exception):
    """Raised when a stored file cannot be safely served."""


_SERVING_OWNER_CONFIG = {
    StoredFile.CATEGORY_PROFILE_IMAGE: (User, 'profile_owner'),
    StoredFile.CATEGORY_COMPANY_LOGO: (Company, 'company_owner'),
    StoredFile.CATEGORY_RESUME: (Resume, 'resume_owner'),
}


def verify_current_clean_stored_file(owner, category, file_field):
    """Verify a matching, clean, current, promoted StoredFile before serving."""
    config = _SERVING_OWNER_CONFIG.get(category)
    if config is None or owner is None or file_field is None:
        raise StoredFileUnavailable()

    expected_model, owner_field = config
    if not isinstance(owner, expected_model) or getattr(owner, 'pk', None) is None:
        raise StoredFileUnavailable()

    try:
        field_name = file_field.name
    except Exception:
        raise StoredFileUnavailable() from None

    if not field_name or not isinstance(field_name, str):
        raise StoredFileUnavailable()

    try:
        matches = list(
            StoredFile.objects.filter(
                **{
                    owner_field: owner,
                    'category': category,
                    'is_current': True,
                }
            )[:2]
        )
    except Exception:
        raise StoredFileUnavailable() from None

    if len(matches) != 1:
        raise StoredFileUnavailable()

    record = matches[0]
    owner_ids = {
        StoredFile.CATEGORY_PROFILE_IMAGE: record.profile_owner_id,
        StoredFile.CATEGORY_COMPANY_LOGO: record.company_owner_id,
        StoredFile.CATEGORY_RESUME: record.resume_owner_id,
    }
    assigned_owners = [
        cat for cat, oid in owner_ids.items() if oid is not None
    ]
    if assigned_owners != [category] or owner_ids[category] != owner.pk:
        raise StoredFileUnavailable()

    if (
        record.category != category
        or record.status != StoredFile.STATUS_CLEAN
        or record.is_current is not True
        or not record.permanent_name
        or record.permanent_name != field_name
        or record.promoted_at is None
    ):
        raise StoredFileUnavailable()

    return record


def _read_stored_file(file_field, max_bytes):
    try:
        name = file_field.name
    except Exception:
        raise StoredFileUnavailable() from None

    if not name:
        raise StoredFileUnavailable()

    try:
        exists = file_field.storage.exists(name)
    except Exception:
        raise StoredFileUnavailable() from None

    if not exists:
        raise StoredFileUnavailable()

    try:
        with file_field.open('rb') as stored_file:
            data = stored_file.read(max_bytes + 1)
    except Exception:
        raise StoredFileUnavailable() from None

    if not data or not isinstance(data, (bytes, bytearray)) or len(data) > max_bytes:
        raise StoredFileUnavailable()

    return bytes(data)


def build_image_file_response(file_field, safe_name_stem, *, owner=None, category=None):
    """Return an inline, validated raster-image response for a stored image."""
    if category not in (
        StoredFile.CATEGORY_PROFILE_IMAGE,
        StoredFile.CATEGORY_COMPANY_LOGO,
    ):
        raise StoredFileUnavailable()

    verify_current_clean_stored_file(owner, category, file_field)

    try:
        extension = Path(file_field.name).suffix.lower()
    except Exception:
        raise StoredFileUnavailable() from None

    image_type = IMAGE_CONTENT_TYPES.get(extension)
    if image_type is None:
        raise StoredFileUnavailable()

    data = _read_stored_file(file_field, MAX_IMAGE_SERVING_BYTES)
    try:
        validate_image_content(data, extension)
    except InvalidFileContent:
        raise StoredFileUnavailable() from None

    content_type, canonical_extension = image_type
    response = FileResponse(
        io.BytesIO(data),
        content_type=content_type,
        as_attachment=False,
        filename=f'{safe_name_stem}{canonical_extension}',
    )
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def build_resume_file_response(file_field, *, owner=None):
    """Return a validated attachment response for a stored PDF or DOCX resume."""
    verify_current_clean_stored_file(owner, StoredFile.CATEGORY_RESUME, file_field)

    try:
        extension = Path(file_field.name).suffix.lower()
    except Exception:
        raise StoredFileUnavailable() from None

    resume_type = RESUME_CONTENT_TYPES.get(extension)
    if resume_type is None:
        raise StoredFileUnavailable()

    content_type, canonical_extension, validator = resume_type
    data = _read_stored_file(file_field, MAX_RESUME_SERVING_BYTES)
    try:
        validator(data)
    except InvalidFileContent:
        raise StoredFileUnavailable() from None

    response = FileResponse(
        io.BytesIO(data),
        content_type=content_type,
        as_attachment=True,
        filename=f'resume{canonical_extension}',
    )
    response['X-Content-Type-Options'] = 'nosniff'
    return response
