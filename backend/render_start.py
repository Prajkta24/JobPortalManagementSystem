"""Render process supervisor for Django, ClamAV updates, and StoredFile work."""

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from api.runtime_health import (
    WORKER_BATCH_LIMIT,
    WORKER_INTERVAL_SECONDS,
    WorkerHeartbeat,
    worker_is_stale,
    worker_stale_after_seconds,
    write_runtime_health,
)


STOP = threading.Event()
CHILDREN = []
SCANNER_HEALTH_CHECK_INTERVAL_SECONDS = 300


def stop_children(_signum=None, _frame=None):
    STOP.set()
    for child in CHILDREN:
        if child.poll() is None:
            child.terminate()


def worker_loop(heartbeat):
    from django.core.management import call_command

    while not STOP.is_set():
        heartbeat.mark_batch_started()
        succeeded = False
        try:
            call_command(
                "process_stored_files",
                run=True,
                limit=WORKER_BATCH_LIMIT,
            )
            succeeded = True
        except Exception:
            # Worker and file pipeline code emits redacted per-file events.
            print("StoredFile worker batch failed; it will retry next cycle.", file=sys.stderr, flush=True)
        finally:
            heartbeat.mark_batch_completed(succeeded)
        STOP.wait(WORKER_INTERVAL_SECONDS)


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from api.stored_file_worker import get_configured_scanner

    heartbeat = WorkerHeartbeat()
    try:
        write_runtime_health(
            heartbeat.snapshot(
                worker_thread_alive=False,
                scanner_healthy=False,
                freshclam_alive=False,
            )
        )
    except OSError:
        print("Runtime health status could not be initialized.", file=sys.stderr, flush=True)
        return 1

    static_manifest = Path(settings.STATIC_ROOT) / 'staticfiles.json'
    if not static_manifest.is_file():
        call_command('collectstatic', interactive=False, verbosity=0)

    freshclam_config = "/app/freshclam.conf"
    subprocess.run(
        ["freshclam", f"--config-file={freshclam_config}"],
        check=True,
    )
    try:
        get_configured_scanner().check_health()
    except Exception:
        print("ClamAV scanner or signature database is unavailable.", file=sys.stderr, flush=True)
        return 1

    updater = None
    web = None
    worker = None
    exit_code = 1
    worker_max_age = worker_stale_after_seconds(
        settings.CLAMAV_SCAN_TIMEOUT_SECONDS
    )
    worker_join_timeout = (
        WORKER_BATCH_LIMIT * settings.CLAMAV_SCAN_TIMEOUT_SECONDS + 30
    )
    try:
        signal.signal(signal.SIGTERM, stop_children)
        signal.signal(signal.SIGINT, stop_children)
        updater = subprocess.Popen(
            [
                "freshclam",
                f"--config-file={freshclam_config}",
                "--daemon",
                "--foreground",
            ]
        )
        CHILDREN.append(updater)

        port = os.environ.get("PORT", "10000")
        web = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "gunicorn",
                "config.wsgi:application",
                "--bind",
                f"0.0.0.0:{port}",
                "--workers",
                "2",
                "--threads",
                "2",
                "--timeout",
                "60",
            ]
        )
        CHILDREN.append(web)

        worker = threading.Thread(
            target=worker_loop,
            args=(heartbeat,),
            name="stored-file-worker",
            daemon=True,
        )
        heartbeat.mark_worker_started()
        worker.start()
        scanner_healthy = True
        next_scanner_check = time.monotonic() + SCANNER_HEALTH_CHECK_INTERVAL_SECONDS
        exit_code = 0

        while not STOP.wait(1):
            now = time.time()
            worker_alive = worker.is_alive()
            freshclam_alive = updater.poll() is None
            web_alive = web.poll() is None
            status_snapshot = heartbeat.snapshot(
                worker_thread_alive=worker_alive,
                scanner_healthy=scanner_healthy,
                freshclam_alive=freshclam_alive,
                supervisor_heartbeat_at=now,
            )
            try:
                write_runtime_health(status_snapshot)
            except OSError:
                print("Runtime health status could not be updated.", file=sys.stderr, flush=True)
                exit_code = 1
                break

            if not worker_alive:
                print("StoredFile worker stopped unexpectedly.", file=sys.stderr, flush=True)
                exit_code = 1
                break
            if worker_is_stale(
                status_snapshot,
                now=now,
                max_age_seconds=worker_max_age,
            ):
                print("StoredFile worker heartbeat became stale.", file=sys.stderr, flush=True)
                exit_code = 1
                break
            if not freshclam_alive:
                print("ClamAV definition updater exited; stopping API service.", file=sys.stderr, flush=True)
                exit_code = updater.returncode or 1
                break
            if not web_alive:
                exit_code = web.returncode or 1
                break

            if time.monotonic() >= next_scanner_check:
                try:
                    get_configured_scanner().check_health()
                except Exception:
                    scanner_healthy = False
                    status_snapshot = heartbeat.snapshot(
                        worker_thread_alive=worker_alive,
                        scanner_healthy=False,
                        freshclam_alive=freshclam_alive,
                        supervisor_heartbeat_at=time.time(),
                    )
                    try:
                        write_runtime_health(status_snapshot)
                    except OSError:
                        pass
                    print("ClamAV scanner or signature database became unavailable.", file=sys.stderr, flush=True)
                    exit_code = 1
                    break
                next_scanner_check = (
                    time.monotonic() + SCANNER_HEALTH_CHECK_INTERVAL_SECONDS
                )
    finally:
        STOP.set()
        for child in CHILDREN:
            if child.poll() is None:
                child.terminate()
        for child in CHILDREN:
            try:
                child.wait(timeout=20)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if worker is not None:
            worker.join(timeout=worker_join_timeout)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
