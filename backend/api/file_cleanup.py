import logging

from django.db import transaction

logger = logging.getLogger(__name__)


def _is_stored_file_referenced(name):
    from .models import Company, Resume, StoredFile, User

    return (
        User.objects.filter(profile_image=name).exists()
        or Company.objects.filter(logo=name).exists()
        or Resume.objects.filter(file_path=name).exists()
        or StoredFile.objects.filter(permanent_name=name, is_current=True).exists()
    )


def _delete_stored_file_if_unreferenced(storage, name):
    if not storage or not name:
        return

    try:
        if _is_stored_file_referenced(name):
            return
        if not storage.exists(name):
            return
        storage.delete(name)
    except Exception:
        logger.warning('Failed to delete an unreferenced stored file.')


def schedule_stored_file_deletion(storage, name):
    if not storage or not name:
        return

    transaction.on_commit(
        lambda: _delete_stored_file_if_unreferenced(storage, name)
    )
