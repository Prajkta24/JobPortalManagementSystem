"""Thread-safe worker heartbeat and private supervisor status exchange."""

import json
import math
import os
import tempfile
import threading
import time
from pathlib import Path


RUNTIME_HEALTH_PATH = Path('/tmp/jobentry-runtime-health.json')
WORKER_INTERVAL_SECONDS = 60
WORKER_BATCH_LIMIT = 3
WORKER_STARTUP_GRACE_SECONDS = 30
SUPERVISOR_STALE_AFTER_SECONDS = 30


class WorkerHeartbeat:
    """Keep the single in-process worker's batch timestamps synchronized."""

    def __init__(self):
        self._lock = threading.Lock()
        self._worker_started_at = None
        self._last_attempted_batch_at = None
        self._last_completed_batch_at = None
        self._last_successful_batch_at = None
        self._batch_in_progress = False

    def mark_worker_started(self):
        with self._lock:
            self._worker_started_at = time.time()

    def mark_batch_started(self):
        now = time.time()
        with self._lock:
            self._last_attempted_batch_at = now
            self._batch_in_progress = True

    def mark_batch_completed(self, succeeded):
        now = time.time()
        with self._lock:
            self._last_completed_batch_at = now
            self._batch_in_progress = False
            if succeeded:
                self._last_successful_batch_at = now

    def snapshot(
        self,
        *,
        worker_thread_alive,
        scanner_healthy,
        freshclam_alive,
        supervisor_heartbeat_at=None,
    ):
        with self._lock:
            return {
                'worker_thread_alive': bool(worker_thread_alive),
                'worker_started_at': self._worker_started_at,
                'last_attempted_batch_at': self._last_attempted_batch_at,
                'last_completed_batch_at': self._last_completed_batch_at,
                'last_successful_batch_at': self._last_successful_batch_at,
                'batch_in_progress': self._batch_in_progress,
                'scanner_healthy': bool(scanner_healthy),
                'freshclam_alive': bool(freshclam_alive),
                'supervisor_heartbeat_at': (
                    time.time()
                    if supervisor_heartbeat_at is None
                    else supervisor_heartbeat_at
                ),
            }


def worker_stale_after_seconds(scan_timeout_seconds):
    """Allow a full bounded batch, the normal idle interval, and a margin."""
    try:
        scan_timeout = float(scan_timeout_seconds)
    except (TypeError, ValueError):
        return WORKER_STARTUP_GRACE_SECONDS
    if scan_timeout <= 0:
        return WORKER_STARTUP_GRACE_SECONDS
    return max(
        WORKER_INTERVAL_SECONDS * 2,
        WORKER_BATCH_LIMIT * scan_timeout + WORKER_INTERVAL_SECONDS + 30,
    )


def _valid_timestamp(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    timestamp = float(value)
    return timestamp if math.isfinite(timestamp) else None


def worker_is_stale(status, *, now=None, max_age_seconds, startup_grace_seconds=None):
    if not isinstance(status, dict) or status.get('worker_thread_alive') is not True:
        return True

    current_time = time.time() if now is None else float(now)
    max_age = float(max_age_seconds)
    if not math.isfinite(max_age) or max_age <= 0:
        return True
    startup_grace = (
        WORKER_STARTUP_GRACE_SECONDS
        if startup_grace_seconds is None
        else float(startup_grace_seconds)
    )
    started_at = _valid_timestamp(status.get('worker_started_at'))
    attempted_at = _valid_timestamp(status.get('last_attempted_batch_at'))

    if started_at is None:
        return True
    if attempted_at is None:
        return current_time - started_at > startup_grace

    if status.get('batch_in_progress') is True:
        activity_at = attempted_at
    else:
        activity_at = _valid_timestamp(status.get('last_completed_batch_at'))
        if activity_at is None:
            return True

    age = current_time - activity_at
    return age < -5 or age > max_age


def runtime_health_is_ready(
    status,
    *,
    now=None,
    worker_max_age_seconds,
    supervisor_max_age_seconds=SUPERVISOR_STALE_AFTER_SECONDS,
):
    if not isinstance(status, dict):
        return False
    if status.get('scanner_healthy') is not True:
        return False
    if status.get('freshclam_alive') is not True:
        return False
    if _valid_timestamp(status.get('last_attempted_batch_at')) is None:
        return False
    if worker_is_stale(
        status,
        now=now,
        max_age_seconds=worker_max_age_seconds,
    ):
        return False

    current_time = time.time() if now is None else float(now)
    supervisor_max_age = float(supervisor_max_age_seconds)
    if not math.isfinite(supervisor_max_age) or supervisor_max_age <= 0:
        return False
    supervisor_at = _valid_timestamp(status.get('supervisor_heartbeat_at'))
    if supervisor_at is None:
        return False
    supervisor_age = current_time - supervisor_at
    return -5 <= supervisor_age <= supervisor_max_age


def write_runtime_health(status, path=RUNTIME_HEALTH_PATH):
    """Atomically replace the private status snapshot using a mode-0600 file."""
    target = Path(path)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix='.jobentry-runtime-health-',
        dir=str(target.parent),
    )
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            json.dump(status, output, separators=(',', ':'), allow_nan=False)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_name, target)
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass


def read_runtime_health(path=RUNTIME_HEALTH_PATH):
    """Read a complete status snapshot, returning None when it is unavailable."""
    try:
        with Path(path).open('r', encoding='utf-8') as source:
            status = json.load(source)
    except (OSError, ValueError, TypeError):
        return None
    return status if isinstance(status, dict) else None
