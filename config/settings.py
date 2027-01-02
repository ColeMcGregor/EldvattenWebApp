
"""Django settings for the EldVatten application."""

from pathlib import Path
import os

# Project root used to locate templates, static files, and private media.
BASE_DIR = Path(__file__).resolve().parent.parent


# Development defaults. Production must set DEBUG off and supply its own secrets.

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]

DEBUG = os.environ.get("DJANGO_DEBUG", "False") == "True"

ALLOWED_HOSTS = os.environ.get(
    "DJANGO_ALLOWED_HOSTS",
    ""
).split(",")


# Trusted proxies for audit IP identification

AUDIT_TRUSTED_PROXY_CIDRS = tuple(
    address.strip()
    for address in os.environ.get(
        "AUDIT_TRUSTED_PROXY_CIDRS",
        "",
    ).split(",")
    if address.strip()
)


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    "core",
    "accounts",
    "actions",
    "organization",
    "events",
    "community",
    "messaging",
    "voting",
    "notifications",
    "resources",
    "audit",
    "administration",
    "announcements",
    "feedback",
]

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.services.AccountStatusBackend"]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    "accounts.services.AccountAccessMiddleware",
    "accounts.services.time_zone_middleware",
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        "DIRS": [BASE_DIR / "templates"],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.device.mobile_app',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.1/ref/settings/#databases

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["POSTGRES_DB"],
        "USER": os.environ["POSTGRES_USER"],
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = 'en-us'

# Default for visitors. Signed-in users see times in their own zone.
TIME_ZONE = "America/New_York"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)

STATIC_URL = 'static/'

STATICFILES_DIRS = [
    BASE_DIR / "static",
]


# Private uploaded files

PRIVATE_MEDIA_ROOT = BASE_DIR / "private_media"


# Email
# https://docs.djangoproject.com/en/5.2/topics/email/
#
# Local development writes messages to the console. Production uses SMTP.
# Empty environment values fall back to the defaults below.

EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND") or (
    "django.core.mail.backends.console.EmailBackend"
    if DEBUG
    else "django.core.mail.backends.smtp.EmailBackend"
)

DEFAULT_FROM_EMAIL = (
    os.environ.get("DEFAULT_FROM_EMAIL")
    or "EldVatten <noreply@localhost>"
)

EMAIL_HOST = os.environ.get("EMAIL_HOST") or "localhost"

EMAIL_PORT = int(os.environ.get("EMAIL_PORT") or "587")

EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")

EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")

EMAIL_USE_SSL = (
    (os.environ.get("EMAIL_USE_SSL") or "False").strip().lower()
    in {"1", "true", "yes"}
)

EMAIL_USE_TLS = (
    (
        os.environ.get("EMAIL_USE_TLS")
        or ("False" if EMAIL_USE_SSL else "True")
    ).strip().lower()
    in {"1", "true", "yes"}
)

EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT") or "10")

if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ValueError(
        "EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be enabled."
    )


# Password recovery

# Reset links expire after one hour.
PASSWORD_RESET_TIMEOUT = 60 * 60

# Behind a reverse proxy the request can look like plain HTTP,
# so production reset links always use HTTPS.
PASSWORD_RESET_USE_HTTPS = not DEBUG


# Logging
#
# Django hides password-reset delivery failures from visitors, and its
# default logging only prints them when DEBUG is on. Always send them
# to the console so they appear in the server logs.

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
    },
    "loggers": {
        "django.contrib.auth": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}


# Web Push

VAPID_PUBLIC_KEY = os.environ.get(
    "VAPID_PUBLIC_KEY",
    "",
)

VAPID_PRIVATE_KEY = os.environ.get(
    "VAPID_PRIVATE_KEY",
    "",
)

VAPID_SUBJECT = os.environ.get(
    "VAPID_SUBJECT",
    "",
)
