from django.db.models.signals import pre_delete
from django.dispatch import receiver

from .file_cleanup import schedule_stored_file_deletion
from .models import Company, Resume, User


def _schedule_file_cleanup(file_field):
    if not file_field:
        return

    name = file_field.name
    if not name:
        return

    schedule_stored_file_deletion(file_field.storage, name)


@receiver(
    pre_delete,
    sender=User,
    dispatch_uid='api.cleanup_user_profile_image_on_delete',
)
def cleanup_user_profile_image_on_delete(sender, instance, **kwargs):
    _schedule_file_cleanup(instance.profile_image)


@receiver(
    pre_delete,
    sender=Resume,
    dispatch_uid='api.cleanup_resume_file_on_delete',
)
def cleanup_resume_file_on_delete(sender, instance, **kwargs):
    _schedule_file_cleanup(instance.file_path)


@receiver(
    pre_delete,
    sender=Company,
    dispatch_uid='api.cleanup_company_logo_on_delete',
)
def cleanup_company_logo_on_delete(sender, instance, **kwargs):
    _schedule_file_cleanup(instance.logo)
