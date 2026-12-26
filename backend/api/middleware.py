"""Middleware for upload limit errors that escape DRF views."""

from django.http import JsonResponse

from .upload_limits import UploadRequestError


class UploadLimitMiddleware:
    """Return controlled upload rejection responses outside DRF.

    DRF views convert ``UploadRequestError`` through DRF's exception handler.
    This middleware covers non-DRF Django views such as admin upload forms so
    oversized uploads also receive a controlled error response there.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if not isinstance(exception, UploadRequestError):
            return None

        detail = getattr(exception, 'detail', None)
        message = (
            str(detail)
            if detail is not None
            else 'Upload request was rejected.'
        )
        return JsonResponse({'detail': message}, status=exception.status_code)
