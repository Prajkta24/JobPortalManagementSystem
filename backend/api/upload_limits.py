"""Early upload size enforcement for Django multipart parsing.

The limits in this module mirror the API serializer limits and are enforced in
a Django upload handler before and while multipart data is streamed. This keeps
oversized files from being buffered or written to final media storage before
DRF serializer validation runs.
"""

from django.core.files.uploadhandler import FileUploadHandler
from rest_framework.exceptions import APIException


MAX_IMAGE_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_RESUME_UPLOAD_BYTES = 5 * 1024 * 1024

# A 5 MiB resume plus multipart boundaries and form fields must still fit.
MAX_UPLOAD_REQUEST_BYTES = 6 * 1024 * 1024

UPLOAD_FIELD_LIMITS = {
    'profile_image': MAX_IMAGE_UPLOAD_BYTES,
    'logo': MAX_IMAGE_UPLOAD_BYTES,
    'file_path': MAX_RESUME_UPLOAD_BYTES,
}
DEFAULT_UPLOAD_FIELD_LIMIT = MAX_RESUME_UPLOAD_BYTES


class UploadRequestError(APIException):
    """Base exception for early upload rejection."""

    default_detail = 'Upload request was rejected.'
    default_code = 'upload_rejected'


class UploadLimitExceeded(UploadRequestError):
    status_code = 413
    default_detail = 'Uploaded file or request body exceeds the allowed size limit.'
    default_code = 'upload_limit_exceeded'


class UploadLimitHandler(FileUploadHandler):
    """Enforce the request-body cap and per-file streaming caps.

    This handler is installed first in ``FILE_UPLOAD_HANDLERS``. It observes
    uploads without storing them and lets the standard memory/temporary-file
    handlers continue only when every limit is respected.
    """

    def __init__(self, request=None):
        super().__init__(request=request)
        self._current_file_bytes = 0
        self._current_file_limit = DEFAULT_UPLOAD_FIELD_LIMIT
        self._total_file_bytes = 0

    def handle_raw_input(
        self,
        input_data,
        META,
        content_length,
        boundary,
        encoding=None,
    ):
        try:
            declared_length = int(content_length) if content_length is not None else 0
        except (TypeError, ValueError):
            declared_length = 0

        if declared_length > MAX_UPLOAD_REQUEST_BYTES:
            raise UploadLimitExceeded(
                'Upload request body exceeds the maximum allowed size.'
            )

        return None

    def new_file(
        self,
        field_name,
        file_name,
        content_type,
        content_length,
        charset=None,
        content_type_extra=None,
    ):
        super().new_file(
            field_name,
            file_name,
            content_type,
            content_length,
            charset,
            content_type_extra,
        )

        self._current_file_limit = UPLOAD_FIELD_LIMITS.get(
            field_name,
            DEFAULT_UPLOAD_FIELD_LIMIT,
        )
        self._current_file_bytes = 0

        try:
            declared_file_length = (
                int(content_length) if content_length is not None else None
            )
        except (TypeError, ValueError):
            declared_file_length = None

        if (
            declared_file_length is not None
            and declared_file_length > self._current_file_limit
        ):
            raise UploadLimitExceeded(
                self._file_limit_message()
            )

    def receive_data_chunk(self, raw_data, start):
        chunk_length = len(raw_data)
        self._current_file_bytes += chunk_length
        self._total_file_bytes += chunk_length

        if self._current_file_bytes > self._current_file_limit:
            self._cleanup_partial_upload()
            raise UploadLimitExceeded(self._file_limit_message())

        if self._total_file_bytes > MAX_UPLOAD_REQUEST_BYTES:
            self._cleanup_partial_upload()
            raise UploadLimitExceeded(
                'Upload request body exceeds the maximum allowed size.'
            )

        return raw_data

    def file_complete(self, file_size):
        return None

    def _file_limit_message(self):
        limit_mib = self._current_file_limit // (1024 * 1024)
        return f'Uploaded file exceeds the {limit_mib} MB limit.'

    def _cleanup_partial_upload(self):
        handlers = getattr(self.request, 'upload_handlers', None)
        if not handlers:
            return

        for handler in handlers:
            if handler is self:
                continue
            file_obj = getattr(handler, 'file', None)
            if file_obj is not None:
                try:
                    file_obj.close()
                except Exception:
                    pass
            try:
                handler.upload_interrupted()
            except Exception:
                pass
