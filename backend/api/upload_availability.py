"""Controlled upload availability for limited public demo deployments."""

from django.conf import settings
from rest_framework.exceptions import APIException


class UploadsUnavailable(APIException):
    status_code = 503
    default_detail = 'File uploads are temporarily unavailable in this demo.'
    default_code = 'uploads_unavailable'


def require_uploads_enabled():
    """Fail before an upload view reads or stores request file data."""
    if not settings.UPLOADS_ENABLED:
        raise UploadsUnavailable()
