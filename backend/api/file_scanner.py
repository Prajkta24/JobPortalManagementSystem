"""Scanner abstraction and orchestrator for quarantined stored files.

This module defines the structured ``ScanResult``, the ``FileScanner``
interface, a deterministic test scanner for Stage 2H-7A, and the
``scan_stored_file`` orchestrator. It does not perform real malware scanning
(ClamAV), touch upload endpoints, or promote files into ``MEDIA_ROOT``.
"""

from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
import hashlib
import hmac
import logging
from pathlib import Path
import re

from .models import StoredFile
from .stored_file_service import (
    OWNER_MODEL_BY_CATEGORY,
    StoredFileServiceError,
    _complete_verified_clean_scan,
    _safe_quarantine_ref,
    _sha256_file,
    get_quarantine_root,
    mark_scan_failed,
    mark_scan_rejected,
    mark_scanning,
    resolve_quarantine_path,
)


logger = logging.getLogger(__name__)

__all__ = [
    'OUTCOME_CLEAN',
    'OUTCOME_REJECTED',
    'OUTCOME_FAILED',
    'ALLOWED_OUTCOMES',
    'FileScannerError',
    'InvalidScannerInputError',
    'InvalidScanResultError',
    'QuarantineIntegrityError',
    'ScanTimeoutError',
    'ScanExecutionError',
    'ScanResult',
    'FileScanner',
    'DeterministicTestScanner',
    'scan_stored_file',
]

OUTCOME_CLEAN = 'clean'
OUTCOME_REJECTED = 'rejected'
OUTCOME_FAILED = 'failed'
ALLOWED_OUTCOMES = frozenset({
    OUTCOME_CLEAN,
    OUTCOME_REJECTED,
    OUTCOME_FAILED,
})

_SHA256_RE = re.compile(r'^[0-9a-fA-F]{64}$')
_SAFE_ERROR_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 _.-]{0,254}$')


class FileScannerError(StoredFileServiceError):
    """Base exception for controlled scanner and orchestration failures."""


class InvalidScannerInputError(FileScannerError):
    """Raised when invalid arguments are passed to the scanner layer."""


class InvalidScanResultError(FileScannerError):
    """Raised when a scanner returns a malformed ScanResult."""


class QuarantineIntegrityError(FileScannerError):
    """Raised when a quarantined file is missing, altered, or hash-mismatched."""


class ScanTimeoutError(FileScannerError):
    """Raised when scanning exceeds the allowed timeout."""


class ScanExecutionError(FileScannerError):
    """Raised when a scanner fails unexpectedly during execution."""


def _validate_metadata_string(value, field_name, max_length, *, required):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise InvalidScanResultError(f'Invalid scan metadata for {field_name}.')
    if value != value.strip():
        raise InvalidScanResultError(f'Invalid scan metadata for {field_name}.')
    if len(value) > max_length or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise InvalidScanResultError(f'Invalid scan metadata for {field_name}.')
    if required and not value:
        raise InvalidScanResultError(f'Missing scan metadata for {field_name}.')
    return value


def _validate_safe_error_code(value, *, required):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise InvalidScanResultError('Invalid scan error code.')
    if value != value.strip():
        raise InvalidScanResultError('Invalid scan error code.')
    if not value:
        if required:
            raise InvalidScanResultError('Scan error code is required.')
        return ''
    if len(value) > 255 or '..' in value or not _SAFE_ERROR_RE.fullmatch(value):
        raise InvalidScanResultError('Invalid scan error code.')
    return value


@dataclass(frozen=True)
class ScanResult:
    """Structured, validated output from a file scanner."""

    outcome: str
    scan_engine: str = ''
    signature_version: str = ''
    sha256: str = ''
    error_code: str = ''

    def __post_init__(self):
        if not isinstance(self.outcome, str) or self.outcome not in ALLOWED_OUTCOMES:
            raise InvalidScanResultError('Unsupported scan outcome.')

        require_clean_meta = self.outcome == OUTCOME_CLEAN
        engine = _validate_metadata_string(
            self.scan_engine,
            'scan_engine',
            64,
            required=True,
        )
        signature = _validate_metadata_string(
            self.signature_version,
            'signature_version',
            128,
            required=require_clean_meta,
        )

        if not isinstance(self.sha256, str):
            raise InvalidScanResultError('Invalid SHA-256 digest in scan result.')

        if self.outcome == OUTCOME_CLEAN:
            if not _SHA256_RE.fullmatch(self.sha256):
                raise InvalidScanResultError('Clean scan result requires a valid SHA-256 digest.')
            normalized_sha = self.sha256.lower()
            error_code = _validate_safe_error_code(self.error_code, required=False)
            if error_code:
                raise InvalidScanResultError('Clean scan result must not include an error code.')
        else:
            if self.sha256:
                if not _SHA256_RE.fullmatch(self.sha256):
                    raise InvalidScanResultError('Invalid SHA-256 digest in scan result.')
                normalized_sha = self.sha256.lower()
            else:
                normalized_sha = ''
            error_code = _validate_safe_error_code(self.error_code, required=True)

        object.__setattr__(self, 'scan_engine', engine)
        object.__setattr__(self, 'signature_version', signature)
        object.__setattr__(self, 'sha256', normalized_sha)
        object.__setattr__(self, 'error_code', error_code)


class FileScanner(ABC):
    """Abstract interface for scanning a quarantined file."""

    @abstractmethod
    def scan(self, quarantine_path: Path, *, category: str, content_type: str) -> ScanResult:
        """Scan ``quarantine_path`` and return a validated ``ScanResult``."""


class DeterministicTestScanner(FileScanner):
    """Deterministic in-process scanner for Stage 2H-7A unit tests only."""

    def __init__(
        self,
        *,
        outcome=OUTCOME_CLEAN,
        scan_engine='deterministic-test',
        signature_version='test-1.0',
        error_code='',
        sha256_override=None,
        exception_to_raise=None,
        pre_scan_hook=None,
        result_override=None,
    ):
        self.outcome = outcome
        self.scan_engine = scan_engine
        self.signature_version = signature_version
        self.error_code = error_code
        self.sha256_override = sha256_override
        self.exception_to_raise = exception_to_raise
        self.pre_scan_hook = pre_scan_hook
        self.result_override = result_override

    def scan(self, quarantine_path: Path, *, category: str, content_type: str) -> ScanResult:
        _validate_scanner_call_args(quarantine_path, category, content_type)

        if self.pre_scan_hook is not None:
            self.pre_scan_hook(quarantine_path, category, content_type)

        if self.exception_to_raise is not None:
            raise self.exception_to_raise

        if self.result_override is not None:
            return self.result_override

        digest = hashlib.sha256()
        with quarantine_path.open('rb') as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                digest.update(chunk)
        computed_sha256 = digest.hexdigest()

        return ScanResult(
            outcome=self.outcome,
            scan_engine=self.scan_engine,
            signature_version=self.signature_version,
            sha256=(
                self.sha256_override
                if self.sha256_override is not None
                else (computed_sha256 if self.outcome == OUTCOME_CLEAN else '')
            ),
            error_code=self.error_code,
        )


def _validate_scanner_call_args(quarantine_path, category, content_type):
    if not isinstance(quarantine_path, Path):
        raise InvalidScannerInputError('Quarantine path must be a Path instance.')
    if category not in OWNER_MODEL_BY_CATEGORY:
        raise InvalidScannerInputError('Unsupported stored-file category.')
    if not isinstance(content_type, str):
        raise InvalidScannerInputError('Content type must be a string.')

    quarantine_root = get_quarantine_root()
    resolved = quarantine_path.resolve(strict=False)
    if quarantine_root not in resolved.parents:
        raise InvalidScannerInputError(
            'Scanner target must remain inside the quarantine root.'
        )


def _invoke_scanner(scanner, quarantine_path, category, content_type, timeout_seconds):
    if timeout_seconds is None:
        return scanner.scan(
            quarantine_path,
            category=category,
            content_type=content_type,
        )

    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(
        scanner.scan,
        quarantine_path,
        category=category,
        content_type=content_type,
    )
    try:
        return future.result(timeout=timeout_seconds)
    except FuturesTimeoutError:
        future.cancel()
        raise TimeoutError('Scanner timed out.') from None
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _fail_scan_safely(scanning_file, safe_error, exc_cls, public_message):
    try:
        mark_scan_failed(scanning_file, safe_error=safe_error)
    except StoredFileServiceError:
        logger.warning(
            'Failed to mark %s as failed after %s.',
            _safe_quarantine_ref(),
            safe_error,
        )
    raise exc_cls(public_message) from None


def scan_stored_file(stored_file, scanner, *, timeout_seconds=None):
    """Orchestrate scanning of an existing pending StoredFile."""
    if not isinstance(stored_file, StoredFile) or stored_file.pk is None:
        raise InvalidScannerInputError('A saved stored-file record is required.')

    if not isinstance(scanner, FileScanner):
        raise InvalidScannerInputError('A valid FileScanner instance is required.')

    if timeout_seconds is not None:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or timeout_seconds <= 0
        ):
            raise InvalidScannerInputError('Timeout must be a positive number of seconds.')

    # Atomically lock and transition pending -> scanning before touching disk.
    scanning_file = mark_scanning(stored_file)

    if not scanning_file.quarantine_name:
        _fail_scan_safely(
            scanning_file,
            'quarantine_file_missing',
            QuarantineIntegrityError,
            'Quarantine file is unavailable for scanning.',
        )

    try:
        quarantine_path = resolve_quarantine_path(scanning_file.quarantine_name)
        if not quarantine_path.is_file():
            raise FileNotFoundError()
        pre_sha256, pre_size = _sha256_file(quarantine_path)
    except (StoredFileServiceError, OSError):
        logger.warning(
            'Quarantine file missing or unreadable for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'quarantine_file_missing',
            QuarantineIntegrityError,
            'Quarantine file is unavailable for scanning.',
        )

    if (
        scanning_file.size_bytes is not None
        and pre_size != scanning_file.size_bytes
    ):
        logger.warning(
            'Quarantine file size mismatch before scan for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'quarantine_size_mismatch',
            QuarantineIntegrityError,
            'Quarantine file size does not match registration metadata.',
        )

    try:
        result = _invoke_scanner(
            scanner,
            quarantine_path,
            scanning_file.category,
            scanning_file.content_type or '',
            timeout_seconds,
        )
    except TimeoutError:
        logger.warning('File scan timed out for %s.', _safe_quarantine_ref())
        _fail_scan_safely(
            scanning_file,
            'scan_timeout',
            ScanTimeoutError,
            'File scan timed out.',
        )
    except InvalidScanResultError:
        logger.warning(
            'Scanner returned an invalid result for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'invalid_scan_result',
            InvalidScanResultError,
            'Scanner returned an invalid scan result.',
        )
    except Exception:
        logger.warning(
            'Unexpected scanner failure for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'scanner_execution_failed',
            ScanExecutionError,
            'File scan failed unexpectedly.',
        )

    if not isinstance(result, ScanResult):
        logger.warning(
            'Scanner returned non-ScanResult object for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'invalid_scan_result',
            InvalidScanResultError,
            'Scanner returned an invalid scan result.',
        )

    if result.outcome == OUTCOME_REJECTED:
        return mark_scan_rejected(scanning_file, safe_error=result.error_code)

    if result.outcome == OUTCOME_FAILED:
        return mark_scan_failed(scanning_file, safe_error=result.error_code)

    # Verify the quarantined file did not change during the scan and matches hash.
    try:
        if not quarantine_path.is_file():
            raise FileNotFoundError()
        post_sha256, post_size = _sha256_file(quarantine_path)
    except OSError:
        logger.warning(
            'Quarantine file disappeared during scan for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'quarantine_file_missing',
            QuarantineIntegrityError,
            'Quarantine file is unavailable after scanning.',
        )

    if post_size != pre_size or not hmac.compare_digest(post_sha256, pre_sha256):
        logger.warning(
            'Quarantine file changed during scan for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'quarantine_file_modified',
            QuarantineIntegrityError,
            'Quarantine file changed during scanning.',
        )

    if not hmac.compare_digest(result.sha256, post_sha256):
        logger.warning(
            'Scanner digest mismatch for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'hash_verification_failed',
            QuarantineIntegrityError,
            'Scanner digest does not match the quarantined file.',
        )

    try:
        return _complete_verified_clean_scan(
            scanning_file,
            verified_sha256=result.sha256,
            scan_engine=result.scan_engine,
            signature_version=result.signature_version,
        )
    except StoredFileServiceError:
        logger.warning(
            'Trusted clean verification failed for %s.',
            _safe_quarantine_ref(),
        )
        _fail_scan_safely(
            scanning_file,
            'hash_verification_failed',
            QuarantineIntegrityError,
            'Quarantine file could not be verified as clean.',
        )
