import hashlib
import os
from collections import Counter, defaultdict

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError


CATEGORY_DEFINITIONS = (
    (
        'profile_images',
        'Profile photos',
        'User.profile_image',
        'profile_images',
    ),
    (
        'company_logos',
        'Company logos',
        'Company.logo',
        'company_logos',
    ),
    (
        'resumes',
        'Resumes',
        'Resume.file_path',
        'resumes',
    ),
)

CATEGORY_BY_PREFIX = {
    prefix: key
    for key, _label, _field_label, prefix in CATEGORY_DEFINITIONS
}

CATEGORY_LABELS = {
    key: label
    for key, label, _field_label, _prefix in CATEGORY_DEFINITIONS
}
CATEGORY_LABELS['other'] = 'Other/unclassified'


def _redact_name(name):
    digest = hashlib.sha256(name.encode('utf-8')).hexdigest()[:10]
    return f'<ref:{digest}>'


def _redact_directory(name):
    digest = hashlib.sha256(name.encode('utf-8')).hexdigest()[:10]
    return f'<dir:{digest}>'


def _normalize_storage_name(name):
    if not name:
        return None

    normalized = str(name).replace('\\', '/').strip()
    while normalized.startswith('./'):
        normalized = normalized[2:]
    normalized = normalized.lstrip('/')

    return normalized or None


def _category_for_file(name):
    for prefix, category in CATEGORY_BY_PREFIX.items():
        if name.startswith(f'{prefix}/'):
            return category
    return 'other'


def _scan_storage(root):
    files = {}
    empty_directories = []
    errors = []

    def walk(current_path, relative_path):
        try:
            with os.scandir(current_path) as scanner:
                entries = sorted(
                    list(scanner),
                    key=lambda entry: entry.name,
                )
        except OSError:
            errors.append(relative_path or '.')
            return

        directories = []
        file_entries = []

        for entry in entries:
            try:
                is_directory = entry.is_dir(follow_symlinks=False)
            except OSError:
                child_relative = (
                    f'{relative_path}/{entry.name}'
                    if relative_path
                    else entry.name
                )
                errors.append(child_relative)
                continue

            if is_directory:
                directories.append(entry)
            else:
                file_entries.append(entry)

        if relative_path and not directories and not file_entries:
            empty_directories.append(relative_path)

        for entry in file_entries:
            child_relative = (
                f'{relative_path}/{entry.name}'
                if relative_path
                else entry.name
            )

            try:
                stat_result = entry.stat(follow_symlinks=False)
            except OSError:
                errors.append(child_relative)
                continue

            files[child_relative] = stat_result.st_size

        for entry in directories:
            child_relative = (
                f'{relative_path}/{entry.name}'
                if relative_path
                else entry.name
            )
            walk(entry.path, child_relative)

    walk(root, '')

    return files, sorted(empty_directories), errors


class Command(BaseCommand):
    help = (
        'Read-only media orphan audit. Requires --dry-run and never changes '
        'files or database records.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Required: run the audit without changing any files or records.',
        )

    def handle(self, *args, **options):
        if not options['dry_run']:
            raise CommandError(
                'audit_media is dry-run only; pass --dry-run. '
                'No files or database records were changed.'
            )

        try:
            from api.models import Company, Resume, User
        except Exception as exc:
            raise CommandError(
                'Unable to load media reference models.'
            ) from exc

        model_fields = {
            'profile_images': (User, 'profile_image'),
            'company_logos': (Company, 'logo'),
            'resumes': (Resume, 'file_path'),
        }

        references = {}
        for key, _label, _field_label, _prefix in CATEGORY_DEFINITIONS:
            model, field_name = model_fields[key]
            try:
                raw_values = model.objects.values_list(
                    field_name,
                    flat=True,
                )
                names = [
                    normalized
                    for value in raw_values
                    if (
                        normalized := _normalize_storage_name(value)
                    )
                ]
            except Exception as exc:
                raise CommandError(
                    f'Unable to read database references for {key}.'
                ) from exc

            references[key] = names

        try:
            root = os.path.abspath(os.fspath(default_storage.location))
        except Exception as exc:
            raise CommandError(
                'Configured media storage does not expose a filesystem location.'
            ) from exc

        if not os.path.exists(root):
            raise CommandError(
                'Media storage root is missing or unavailable; '
                'audit could not complete.'
            )

        if not os.path.isdir(root):
            raise CommandError(
                'Media storage root is not a directory; '
                'audit could not complete.'
            )

        if not os.access(root, os.R_OK | os.X_OK):
            raise CommandError(
                'Media storage root is not readable; '
                'audit could not complete.'
            )

        disk_files, empty_directories, scan_errors = _scan_storage(root)

        self._write_report(
            references=references,
            disk_files=disk_files,
            empty_directories=empty_directories,
            scan_errors=scan_errors,
        )

        if scan_errors:
            raise CommandError(
                'Media audit could not complete reliably because '
                f'{len(scan_errors)} storage path(s) were inaccessible.'
            )

    def _write_report(
        self,
        references,
        disk_files,
        empty_directories,
        scan_errors,
    ):
        all_reference_counter = Counter()
        category_counters = {}

        for key, _label, _field_label, _prefix in CATEGORY_DEFINITIONS:
            counter = Counter(references[key])
            category_counters[key] = counter
            all_reference_counter.update(counter)

        all_reference_names = set(all_reference_counter)
        disk_names = set(disk_files)

        unreferenced_files = {
            name: size
            for name, size in disk_files.items()
            if name not in all_reference_names
        }
        unreferenced_by_category = defaultdict(list)
        for name, size in unreferenced_files.items():
            unreferenced_by_category[_category_for_file(name)].append(
                (name, size)
            )

        self.stdout.write('JobEntry media audit (dry-run, read-only)')
        self.stdout.write(
            'Mode: --dry-run; no files or database records will be changed.'
        )
        self.stdout.write('')

        for key, label, field_label, _prefix in CATEGORY_DEFINITIONS:
            counter = category_counters[key]
            unique_names = set(counter)
            present_names = unique_names & disk_names
            missing_names = sorted(unique_names - disk_names)
            duplicate_names = sorted(
                name
                for name, count in counter.items()
                if count > 1
            )
            category_unreferenced = sorted(
                unreferenced_by_category[key]
            )

            self.stdout.write(f'{label} ({field_label}):')
            self.stdout.write(
                f'  Database references: {len(references[key])}'
            )
            self.stdout.write(
                f'  Unique storage names: {len(unique_names)}'
            )
            self.stdout.write(f'  Present: {len(present_names)}')
            self.stdout.write(f'  Missing: {len(missing_names)}')
            self.stdout.write(
                f'  Duplicate references: {len(duplicate_names)}'
            )
            self.stdout.write(
                '  Unreferenced files: '
                f'{len(category_unreferenced)}'
            )

            if missing_names:
                self.stdout.write('  Missing references:')
                for name in missing_names:
                    self.stdout.write(f'    {_redact_name(name)}')

            if duplicate_names:
                self.stdout.write('  Duplicate storage names:')
                for name in duplicate_names:
                    self.stdout.write(
                        f'    {_redact_name(name)} '
                        f'({counter[name]} references)'
                    )

            if category_unreferenced:
                self.stdout.write('  Unreferenced file details:')
                for name, size in category_unreferenced:
                    self.stdout.write(
                        f'    {_redact_name(name)} ({size} bytes)'
                    )

            self.stdout.write('')

        other_unreferenced = sorted(unreferenced_by_category['other'])
        self.stdout.write(f"{CATEGORY_LABELS['other']}:")
        self.stdout.write(
            f'  Unreferenced files: {len(other_unreferenced)}'
        )
        if other_unreferenced:
            self.stdout.write('  Unreferenced file details:')
            for name, size in other_unreferenced:
                self.stdout.write(
                    f'    {_redact_name(name)} ({size} bytes)'
                )
        self.stdout.write('')

        duplicate_reference_names = sorted(
            name
            for name, count in all_reference_counter.items()
            if count > 1
        )

        total_size = sum(disk_files.values())

        self.stdout.write('Storage and audit summary:')
        self.stdout.write(
            f'  Total files on disk: {len(disk_files)}'
        )
        self.stdout.write(
            f'  Total storage size: {total_size} bytes'
        )
        self.stdout.write(
            f'  Total unreferenced files: {len(unreferenced_files)}'
        )
        self.stdout.write(
            '  Duplicate storage names (all categories): '
            f'{len(duplicate_reference_names)}'
        )
        for name in duplicate_reference_names:
            categories = sorted(
                key
                for key, counter in category_counters.items()
                if counter.get(name)
            )
            self.stdout.write(
                f'    {_redact_name(name)} '
                f'({all_reference_counter[name]} references; '
                f'{", ".join(categories)})'
            )

        self.stdout.write(
            f'  Empty directories: {len(empty_directories)}'
        )
        for directory in empty_directories:
            self.stdout.write(
                f'    {_redact_directory(directory)}'
            )

        self.stdout.write(f'  Storage scan errors: {len(scan_errors)}')

        if scan_errors:
            self.stdout.write(
                '  Result: INCOMPLETE - storage paths were inaccessible.'
            )
        else:
            self.stdout.write(
                '  Result: COMPLETE - dry-run only; no files or database '
                'records were changed.'
            )
