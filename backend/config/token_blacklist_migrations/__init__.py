"""Local overlay for the installed SimpleJWT token blacklist migrations."""

from rest_framework_simplejwt.token_blacklist import migrations as _upstream


# Keep later migration files supplied by the pinned SimpleJWT package visible
# to Django's migration loader. The local 0001_initial.py takes precedence.
__path__ = [*__path__, *_upstream.__path__]
