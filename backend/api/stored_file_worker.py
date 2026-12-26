"""Background worker for scanning pending files and promoting clean files.

The worker never marks files clean on its own and never bypasses the scanner
orchestrator. Each stored file is processed independently; a failure on one
file does not stop later files.
"""

from dataclasses import dataclass
import uuid

from django.conf import settings
from django.db.models import Q

from .clamav_scanner import ClamAVScanner
from .file_scanner import (
    FileScanner,
    scan_stored_file,
)
from .models import StoredFile
from .stored_file_service import (
    StoredFileNotFoundError,
    StoredFileServiceError,
    promote_clean_stored_file,
    retry_failed_scan,
)


class ScannerConfigurationError(Exception):
    """Raised when the configured malware scanner is missing or invalid."""


OUTCOME_EVENT_PROMOTED = 'promoted'
OUTCOME_EVENT_SCAN_FAILED = 'scan_failed'
OUTCOME_EVENT_REJECTED = 'rejected'
OUTCOME_EVENT_PROMOTION_FAILED = 'promotion_failed'
OUTCOME_EVENT_RETRY_FAILED = 'retry_failed'
OUTCOME_EVENT_SKIPPED = 'skipped'


EVENT_ORDER = (
    OUTCOME_EVENT_PROMOTED,
    OUTCOME_EVENT_REJECTED,
    OUTCOME_EVENT_SCAN_FAILED,
    OUTCOME_EVENT_PROMOTION_FAILED,
    OUTCOME_EVENT_RETRY_FAILED,
    OUTCOME_EVENT_SKIPPED,
)


@dataclass(frozen=True)
class WorkerEvent:
    file_id: str
    category: str
    outcome: str
    error_code: str = ''


@dataclass(frozen=True)
class WorkerResult:
    events: tuple

    @property
    def scanned(self):
        return sum(
            1
            for event in self.events
            if event.outcome in (
                OUTCOME_EVENT_PROMOTED,
                OUTCOME_EVENT_REJECTED,
                OUTCOME_EVENT_SCAN_FAILED,
                OUTCOME_EVENT_PROMOTION_FAILED,
            )
        )

    @property
    def promoted(self):
        return sum(
            1 for event in self.events
            if event.outcome == OUTCOME_EVENT_PROMOTED
        )

    @property
    def rejected(self):
        return sum(
            1 for event in self.events
            if event.outcome == OUTCOME_EVENT_REJECTED
        )

    @property
    def failures(self):
        return sum(
            1
            for event in self.events
            if event.outcome in (
                OUTCOME_EVENT_SCAN_FAILED,
                OUTCOME_EVENT_PROMOTION_FAILED,
                OUTCOME_EVENT_RETRY_FAILED,
            )
        )


def get_configured_scanner():
    """Build the configured scanner or fail closed."""
    backend = str(
        getattr(settings, 'FILE_SCANNER_BACKEND', 'disabled') or ''
    ).strip().lower()

    if backend == 'disabled':
        raise ScannerConfigurationError(
            'No file scanner backend is configured. Set '
            'JOBENTRY_FILE_SCANNER_BACKEND=clamav.'
        )

    if backend == 'clamav':
        command = getattr(settings, 'CLAMAV_SCAN_COMMAND', 'clamscan')
        timeout_seconds = getattr(
            settings,
            'CLAMAV_SCAN_TIMEOUT_SECONDS',
            60,
        )
        try:
            return ClamAVScanner(
                command=command,
                timeout_seconds=timeout_seconds,
                version_timeout_seconds=min(10, timeout_seconds),
            )
        except Exception:
            raise ScannerConfigurationError(
                'The configured ClamAV scanner settings are invalid.'
            ) from None

    raise ScannerConfigurationError(
        'Unsupported file scanner backend configuration.'
    )


def _is_clean_unpromoted(record):
    return (
        record.status == StoredFile.STATUS_CLEAN
        and not record.permanent_name
        and not record.is_current
        and record.promoted_at is None
    )


def _select_candidates(*, file_id, retry_failed, limit):
    queryset = StoredFile.objects.all().order_by('created_at', 'pk')

    if file_id is not None:
        queryset = queryset.filter(pk=file_id)
        return list(queryset[:1])

    status_filter = Q(status=StoredFile.STATUS_PENDING) | Q(
        status=StoredFile.STATUS_CLEAN,
        permanent_name='',
        is_current=False,
        promoted_at__isnull=True,
    )
    if retry_failed:
        status_filter |= Q(status=StoredFile.STATUS_FAILED)

    queryset = queryset.filter(status_filter)
    if limit is not None:
        return list(queryset[:limit])
    return list(queryset)


def _safe_error_code(record, default):
    value = getattr(record, 'scan_error', '') or ''
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 255
        or '..' in value
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        return default
    return value


def _process_one(record, scanner, *, promote, retry_failed):
    if record.status == StoredFile.STATUS_FAILED:
        if not retry_failed:
            return WorkerEvent(
                file_id=str(record.pk),
                category=record.category,
                outcome=OUTCOME_EVENT_SKIPPED,
                error_code='retry_not_requested',
            )
        try:
            record = retry_failed_scan(record)
        except StoredFileServiceError:
            return WorkerEvent(
                file_id=str(record.pk),
                category=record.category,
                outcome=OUTCOME_EVENT_RETRY_FAILED,
                error_code='retry_failed',
            )

    if _is_clean_unpromoted(record):
        clean_record = record
    elif record.status == StoredFile.STATUS_PENDING:
        try:
            scanned = scan_stored_file(record, scanner)
        except StoredFileServiceError:
            record.refresh_from_db()
            return WorkerEvent(
                file_id=str(record.pk),
                category=record.category,
                outcome=OUTCOME_EVENT_SCAN_FAILED,
                error_code=_safe_error_code(record, 'scan_failed'),
            )

        if scanned.status == StoredFile.STATUS_REJECTED:
            return WorkerEvent(
                file_id=str(record.pk),
                category=record.category,
                outcome=OUTCOME_EVENT_REJECTED,
                error_code=_safe_error_code(scanned, 'malware_detected'),
            )

        if scanned.status != StoredFile.STATUS_CLEAN:
            return WorkerEvent(
                file_id=str(record.pk),
                category=record.category,
                outcome=OUTCOME_EVENT_SCAN_FAILED,
                error_code=_safe_error_code(scanned, 'scan_failed'),
            )

        clean_record = scanned
    else:
        return WorkerEvent(
            file_id=str(record.pk),
            category=record.category,
            outcome=OUTCOME_EVENT_SKIPPED,
            error_code='status_not_processable',
        )

    if not promote:
        return WorkerEvent(
            file_id=str(clean_record.pk),
            category=clean_record.category,
            outcome=OUTCOME_EVENT_SKIPPED,
            error_code='promotion_disabled',
        )

    try:
        promote_clean_stored_file(clean_record)
    except StoredFileServiceError:
        return WorkerEvent(
            file_id=str(clean_record.pk),
            category=clean_record.category,
            outcome=OUTCOME_EVENT_PROMOTION_FAILED,
            error_code='promotion_failed',
        )

    return WorkerEvent(
        file_id=str(clean_record.pk),
        category=clean_record.category,
        outcome=OUTCOME_EVENT_PROMOTED,
    )


def process_stored_files(
    *,
    scanner,
    limit=None,
    retry_failed=False,
    promote=True,
    file_id=None,
):
    """Process pending files, optionally retry failures and promote clean."""
    if not isinstance(scanner, FileScanner):
        raise ScannerConfigurationError('A valid file scanner is required.')
    if limit is not None and (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit <= 0
    ):
        raise ScannerConfigurationError('Limit must be a positive integer.')
    parsed_file_id = None
    if file_id is not None:
        if isinstance(file_id, uuid.UUID):
            parsed_file_id = file_id
        elif isinstance(file_id, str):
            try:
                parsed_file_id = uuid.UUID(file_id.strip())
            except (ValueError, AttributeError):
                raise ScannerConfigurationError(
                    'File id must be a valid UUID.'
                ) from None
        else:
            raise ScannerConfigurationError('File id must be a valid UUID.')

    candidates = _select_candidates(
        file_id=parsed_file_id,
        retry_failed=retry_failed,
        limit=limit,
    )

    if parsed_file_id is not None and not candidates:
        raise StoredFileNotFoundError('Stored-file record was not found.')

    events = []
    for record in candidates:
        try:
            event = _process_one(
                record,
                scanner,
                promote=promote,
                retry_failed=retry_failed,
            )
        except Exception:
            record.refresh_from_db()
            event = WorkerEvent(
                file_id=str(record.pk),
                category=record.category,
                outcome=OUTCOME_EVENT_SCAN_FAILED,
                error_code='worker_unexpected_error',
            )
        events.append(event)

    return WorkerResult(events=tuple(events))


def pending_summary():
    """Return non-sensitive counts for preview output."""
    return {
        'pending': StoredFile.objects.filter(
            status=StoredFile.STATUS_PENDING,
        ).count(),
        'clean_unpromoted': StoredFile.objects.filter(
            status=StoredFile.STATUS_CLEAN,
            permanent_name='',
            is_current=False,
            promoted_at__isnull=True,
        ).count(),
        'failed': StoredFile.objects.filter(
            status=StoredFile.STATUS_FAILED,
        ).count(),
        'rejected': StoredFile.objects.filter(
            status=StoredFile.STATUS_REJECTED,
        ).count(),
    }
