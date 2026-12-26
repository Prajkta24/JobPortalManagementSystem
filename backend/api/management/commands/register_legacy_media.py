from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from api.legacy_media_service import (
    CATEGORY_CONFIG,
    CATEGORY_ORDER,
    OUTCOME_ALREADY_REGISTERED,
    OUTCOME_AMBIGUOUS_REFERENCE,
    OUTCOME_EXISTING_CONFLICT,
    OUTCOME_INVALID_CONTENT,
    OUTCOME_MISSING_FILE,
    OUTCOME_ORDER,
    OUTCOME_OVERSIZED,
    OUTCOME_REGISTERED,
    OUTCOME_REGISTRATION_FAILED,
    OUTCOME_UNREADABLE_FILE,
    OUTCOME_UNSAFE_REFERENCE,
    OUTCOME_UNSUPPORTED_FORMAT,
    OUTCOME_WOULD_REGISTER,
    LegacyMediaPreflightError,
    process_legacy_media,
)


class Command(BaseCommand):
    help = (
        'Safely discover legacy media references and optionally register '
        'pending private quarantine copies. Dry-run is read-only; actual '
        'registration requires both --apply and --confirm.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Preview candidates without changing files or database records.',
        )
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Register eligible legacy files as pending StoredFile records.',
        )
        parser.add_argument(
            '--confirm',
            action='store_true',
            help='Required explicit confirmation when using --apply.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        apply_changes = options['apply']
        confirm = options['confirm']

        if dry_run and apply_changes:
            raise CommandError(
                'Choose only one of --dry-run or --apply. No changes were made.'
            )

        if not dry_run and not apply_changes:
            raise CommandError(
                'Choose --dry-run for a read-only preview or --apply --confirm '
                'to register legacy files. No changes were made.'
            )

        if apply_changes and not confirm:
            raise CommandError(
                'Actual registration requires both --apply and --confirm. '
                'No changes were made.'
            )

        if dry_run and confirm:
            raise CommandError(
                '--confirm is only valid with --apply. No changes were made.'
            )

        try:
            result = process_legacy_media(apply_changes=apply_changes)
        except LegacyMediaPreflightError as exc:
            raise CommandError(str(exc)) from None

        self._write_report(result)

        if any(
            event.outcome == OUTCOME_REGISTRATION_FAILED
            for event in result.events
        ):
            raise CommandError(
                'One or more legacy media candidates could not be registered. '
                'Review the redacted report and logs.'
            )

    def _write_report(self, result):
        mode = '--apply --confirm' if result.apply_changes else '--dry-run'
        self.stdout.write(f'JobEntry legacy media registration ({mode})')

        if result.apply_changes:
            self.stdout.write(
                'Mode: actual registration; original media files are never '
                'modified or deleted.'
            )
            self.stdout.write(
                'New candidates are registered only as pending non-current '
                'StoredFile records.'
            )
        else:
            self.stdout.write(
                'Mode: --dry-run; no database records, files, quarantine '
                'copies, or directories will be changed.'
            )

        self.stdout.write('')

        for category in CATEGORY_ORDER:
            category_events = [
                event
                for event in result.events
                if event.category == category
            ]
            self.stdout.write(f"{CATEGORY_CONFIG[category]['label']}:")

            if not category_events:
                self.stdout.write('  No legacy references found.')
                self.stdout.write('')
                continue

            for event in category_events:
                duplicate_note = (
                    ' duplicate_content=yes' if event.duplicate_content else ''
                )
                self.stdout.write(
                    f'  {event.reference_id} owner={event.owner_pk} '
                    f'outcome={event.outcome}{duplicate_note}'
                )

            category_counts = Counter(
                event.outcome for event in category_events
            )
            for outcome in OUTCOME_ORDER:
                if category_counts.get(outcome):
                    self.stdout.write(
                        f'  {outcome}: {category_counts[outcome]}'
                    )
            self.stdout.write('')

        outcome_counts = Counter(event.outcome for event in result.events)
        self.stdout.write('Summary:')
        self.stdout.write(
            f'  Legacy references discovered: {len(result.events)}'
        )

        for outcome in OUTCOME_ORDER:
            if outcome_counts.get(outcome):
                self.stdout.write(
                    f'  {outcome}: {outcome_counts[outcome]}'
                )

        self.stdout.write(
            f'  Duplicate content candidates: '
            f'{result.duplicate_content_count}'
        )

        if result.apply_changes:
            if outcome_counts.get(OUTCOME_REGISTERED):
                self.stdout.write(
                    '  Result: legacy files registered as pending only; '
                    'no legacy file was marked clean or made servable.'
                )
            else:
                self.stdout.write(
                    '  Result: no new legacy files were registered.'
                )
        else:
            self.stdout.write(
                '  Result: dry-run only; no database records, files, '
                'quarantine copies, or directories were changed.'
            )
