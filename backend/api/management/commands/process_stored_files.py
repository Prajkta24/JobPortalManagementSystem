from collections import Counter

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.stored_file_service import StoredFileNotFoundError
from api.stored_file_worker import (
    EVENT_ORDER,
    ScannerConfigurationError,
    get_configured_scanner,
    pending_summary,
    process_stored_files,
)


class Command(BaseCommand):
    help = (
        'Scan pending quarantined files with the configured malware scanner '
        'and promote verified clean files. Without --run this command only '
        'prints a read-only preview.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--run',
            action='store_true',
            help='Process files. Without this flag only a preview is printed.',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=None,
            help='Maximum number of files to process in this run.',
        )
        parser.add_argument(
            '--file-id',
            type=str,
            default=None,
            help='Process only one specific StoredFile record UUID.',
        )
        parser.add_argument(
            '--retry-failed',
            action='store_true',
            help='Retry failed scans before processing them.',
        )
        parser.add_argument(
            '--no-promote',
            action='store_true',
            help='Scan files but do not promote clean files into media storage.',
        )

    def handle(self, *args, **options):
        limit = options['limit']
        file_id = options['file_id']

        if limit is not None and limit <= 0:
            raise CommandError('--limit must be a positive integer. No changes were made.')
        if file_id is not None and not str(file_id).strip():
            raise CommandError('--file-id must be a valid UUID. No changes were made.')

        if not options['run']:
            self._write_preview()
            return

        try:
            scanner = get_configured_scanner()
            result = process_stored_files(
                scanner=scanner,
                limit=limit,
                retry_failed=options['retry_failed'],
                promote=not options['no_promote'],
                file_id=file_id,
            )
        except (ScannerConfigurationError, StoredFileNotFoundError) as exc:
            raise CommandError(str(exc)) from None

        self._write_result(result)

        if result.failures:
            raise CommandError(
                'One or more stored files could not be scanned or promoted. '
                'Review the redacted report and logs.'
            )

    def _write_preview(self):
        summary = pending_summary()
        backend = str(
            getattr(settings, 'FILE_SCANNER_BACKEND', 'disabled') or 'disabled'
        ).strip().lower()

        self.stdout.write('JobEntry stored-file worker (preview only)')
        self.stdout.write('Mode: preview; no database records or files were changed.')
        self.stdout.write(f'Configured scanner backend: {backend}')
        self.stdout.write(f"Pending files: {summary['pending']}")
        self.stdout.write(
            f"Clean files awaiting promotion: {summary['clean_unpromoted']}"
        )
        self.stdout.write(f"Failed files: {summary['failed']}")
        self.stdout.write(f"Rejected files: {summary['rejected']}")
        self.stdout.write('Use --run to process files.')

    def _write_result(self, result):
        self.stdout.write('JobEntry stored-file worker')
        self.stdout.write('Mode: --run')

        for event in result.events:
            error_part = f' error={event.error_code}' if event.error_code else ''
            self.stdout.write(
                f'  file_id={event.file_id} category={event.category} '
                f'outcome={event.outcome}{error_part}'
            )

        counts = Counter(event.outcome for event in result.events)
        self.stdout.write('Summary:')
        self.stdout.write(f'  processed: {len(result.events)}')
        for outcome in EVENT_ORDER:
            if counts.get(outcome):
                self.stdout.write(f'  {outcome}: {counts[outcome]}')
        self.stdout.write(f'  failures: {result.failures}')
