"""Production deployment settings for Django Chat."""

from pathlib import Path

from .base import *  # noqa: F403
from .base import ROOT_DIR, env

DEBUG = False
SECRET_KEY = env("DJANGO_SECRET_KEY")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS")
_primary_allowed_host = ALLOWED_HOSTS[0] if ALLOWED_HOSTS else "localhost"

ADMIN_URL = env("DJANGO_ADMIN_URL", default=ADMIN_URL)  # noqa: F405
DJANGO_CHAT_WAGTAIL_ADMIN_PATH = env(  # noqa: F405
    "DJANGO_CHAT_WAGTAIL_ADMIN_PATH",
    default=DJANGO_CHAT_WAGTAIL_ADMIN_PATH,  # noqa: F405
)
WAGTAILADMIN_BASE_URL = env(  # noqa: F405
    "DJANGO_CHAT_WAGTAIL_ADMIN_BASE_URL",
    default=f"https://{_primary_allowed_host}",
)

CSRF_TRUSTED_ORIGINS = env.list(
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    default=[f"https://{host}" for host in ALLOWED_HOSTS if host not in {"localhost", "127.0.0.1"}],
)

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)
SECURE_HSTS_SECONDS = env.int("DJANGO_SECURE_HSTS_SECONDS", default=60)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool(
    "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS",
    default=False,
)
SECURE_HSTS_PRELOAD = env.bool("DJANGO_SECURE_HSTS_PRELOAD", default=False)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

SERVER_EMAIL = env("DJANGO_SERVER_EMAIL", default="server@example.invalid")
DEFAULT_FROM_EMAIL = env("DJANGO_DEFAULT_FROM_EMAIL", default=SERVER_EMAIL)
EMAIL_SUBJECT_PREFIX = "[Django Chat] "

# Without DEBUG Django sends unhandled errors only to ADMINS, which is empty.
# Write them to stderr, which ends up in the journal of the service.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "failed_request": {
            "()": "django_chat.core.log_format.FailedRequestFormatter",
            "format": "{levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "level": "ERROR",
            "formatter": "failed_request",
        },
    },
    "loggers": {"django.request": {"handlers": ["console"]}},
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": env("DJANGO_CACHE_LOCATION", default=str(ROOT_DIR / "cache")),
    },
}
# With the file-based cache django-cast cannot release a finished upload's
# reservation, so the same person would be refused for up to two hours. A file
# lock shared by all workers ends with the upload.
CAST_MEDIA_UPLOAD_LOCK_DIR = str(Path(CACHES["default"]["LOCATION"]) / "upload-locks")

# Transcript speaker labels are editorial content.  The django-cast player
# endpoint is cacheable by default, which is useful for stable public sites but
# can leave staging reviewers looking at an hour-old speaker correction.  Keep
# this opt-in so production can retain the upstream policy while staging always
# reflects the latest reviewed transcript.
if env.bool("DJANGO_CHAT_DISABLE_TRANSCRIPT_CACHE", default=False):
    MIDDLEWARE = [*MIDDLEWARE, "django_chat.core.middleware.DisableTranscriptCacheMiddleware"]  # noqa: F405
