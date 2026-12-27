"""ClamAV-backed malware scanner adapter.

The scanner executes a locally installed ClamAV command with an argument list
(never through a shell), validates that the target is a regular file inside the
private quarantine root, and translates ClamAV outcomes into validated
``ScanResult`` objects. Raw scanner output is never logged or returned to
callers because it may contain internal paths.
"""

import hashlib
from pathlib import Path
import re
import shutil
import subprocess

from .file_scanner import (
    FileScanner,
    InvalidScannerInputError,
    OUTCOME_CLEAN,
    OUTCOME_FAILED,
    OUTCOME_REJECTED,
    ScanExecutionError,
    ScanResult,
    ScanTimeoutError,
)
from .stored_file_service import get_quarantine_root


_VERSION_RE = re.compile(
    r'^ClamAV\s+(?P<version>[A-Za-z0-9._-]+)/(?P<db>[A-Za-z0-9._-]+)'
)


class ClamAVScanner(FileScanner):
    """Run ClamAV against a quarantined file in fail-closed mode."""

    def __init__(
        self,
        *,
        command='clamscan',
        timeout_seconds=60,
        version_timeout_seconds=10,
    ):
        if (
            not isinstance(command, str)
            or not command.strip()
            or command != command.strip()
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in command)
        ):
            raise InvalidScannerInputError('Invalid ClamAV command.')

        for value, field_name in (
            (timeout_seconds, 'timeout_seconds'),
            (version_timeout_seconds, 'version_timeout_seconds'),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or value <= 0
            ):
                raise InvalidScannerInputError(
                    f'{field_name} must be a positive number of seconds.'
                )

        self.command = command
        self.timeout_seconds = timeout_seconds
        self.version_timeout_seconds = version_timeout_seconds
        self._cached_version = None

    def _resolve_executable(self):
        candidate = self.command
        if Path(candidate).is_absolute() or '\\' in candidate or '/' in candidate:
            path = Path(candidate)
            if not path.is_file():
                raise ScanExecutionError('ClamAV executable is unavailable.')
            return str(path)

        resolved = shutil.which(candidate)
        if not resolved:
            raise ScanExecutionError('ClamAV executable is unavailable.')
        return resolved

    def _read_version(self, executable, *, refresh=False):
        if self._cached_version is not None and not refresh:
            return self._cached_version

        try:
            completed = subprocess.run(
                [executable, '--version'],
                capture_output=True,
                text=True,
                timeout=self.version_timeout_seconds,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ScanTimeoutError('ClamAV version check timed out.') from None
        except OSError:
            raise ScanExecutionError('ClamAV executable is unavailable.') from None

        if completed.returncode != 0:
            raise ScanExecutionError('ClamAV version information is unavailable.')

        first_line = (completed.stdout or '').strip().splitlines()
        match = _VERSION_RE.match(first_line[0].strip()) if first_line else None
        if not match:
            raise ScanExecutionError('ClamAV version information is invalid.')

        engine = f"clamav-{match.group('version')}"[:64]
        signature_version = match.group('db')[:128]
        self._cached_version = (engine, signature_version)
        return self._cached_version

    def check_health(self):
        """Verify the configured scanner and loaded signature database only."""
        executable = self._resolve_executable()
        # Health probes must observe the current signature database, rather
        # than a version cached by an earlier scan or probe.
        _, signature_version = self._read_version(executable, refresh=True)
        if not signature_version or not signature_version.strip('0.'):
            raise ScanExecutionError('ClamAV signature database is unavailable.')
        return True

    @staticmethod
    def _validate_target(quarantine_path, category, content_type):
        if not isinstance(quarantine_path, Path):
            raise InvalidScannerInputError('Quarantine path must be a Path instance.')
        if not isinstance(category, str) or not category:
            raise InvalidScannerInputError('Unsupported stored-file category.')
        if not isinstance(content_type, str):
            raise InvalidScannerInputError('Content type must be a string.')

        root = get_quarantine_root()
        try:
            resolved = quarantine_path.resolve(strict=True)
        except (OSError, RuntimeError):
            raise ScanExecutionError('Quarantine file is unavailable for scanning.') from None

        if root not in resolved.parents:
            raise InvalidScannerInputError(
                'Scanner target must remain inside the quarantine root.'
            )
        if resolved.is_symlink() or not resolved.is_file():
            raise ScanExecutionError('Quarantine file is unavailable for scanning.')
        return resolved

    @staticmethod
    def _sha256(path):
        digest = hashlib.sha256()
        with path.open('rb') as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                digest.update(chunk)
        return digest.hexdigest()

    def scan(self, quarantine_path, *, category, content_type):
        path = self._validate_target(quarantine_path, category, content_type)
        executable = self._resolve_executable()

        try:
            file_digest = self._sha256(path)
        except OSError:
            raise ScanExecutionError('Quarantine file could not be read for scanning.') from None

        try:
            completed = subprocess.run(
                [executable, '--no-summary', '--stdout', str(path)],
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ScanTimeoutError('ClamAV scan timed out.') from None
        except OSError:
            raise ScanExecutionError('ClamAV executable is unavailable.') from None

        output = f'{completed.stdout or ""}\n{completed.stderr or ""}'
        detected_marker = 'FOUND' in output.upper()

        if completed.returncode == 0 and not detected_marker:
            engine, signature_version = self._read_version(executable)
            return ScanResult(
                outcome=OUTCOME_CLEAN,
                scan_engine=engine,
                signature_version=signature_version,
                sha256=file_digest,
            )

        if completed.returncode in (0, 1) and detected_marker:
            return ScanResult(
                outcome=OUTCOME_REJECTED,
                scan_engine='clamav',
                signature_version='',
                error_code='malware_detected',
            )

        if completed.returncode == 1:
            return ScanResult(
                outcome=OUTCOME_REJECTED,
                scan_engine='clamav',
                signature_version='',
                error_code='malware_detected',
            )

        return ScanResult(
            outcome=OUTCOME_FAILED,
            scan_engine='clamav',
            signature_version='',
            error_code='scanner_engine_error',
        )
