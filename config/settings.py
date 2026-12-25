"""Settings for UniBridge. The defaults use MongoDB installed on this computer."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DEBUG = os.getenv("DEBUG", "true").lower() == "true"
SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("Set SECRET_KEY in the .env file when DEBUG is false.")
    SECRET_KEY = "local-development-only-not-a-real-secret"

# There is no login, so the site only answers on this computer.
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]

INSTALLED_APPS = [
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "campus_a",
    "campus_b",
    "sync",
    "web",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "web.middleware.DatabaseProblemMiddleware",
]
MESSAGE_STORAGE = "django.contrib.messages.storage.cookie.CookieStorage"

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]


def mongo_database(uri_key, default_uri, name_key, default_name):
    return {
        "ENGINE": "django_mongodb_backend",
        "HOST": os.getenv(uri_key, default_uri),
        "NAME": os.getenv(name_key, default_name),
        # Fail after 5 seconds if MongoDB is not running.
        "OPTIONS": {"serverSelectionTimeoutMS": 5000},
    }


# "default" is Campus A. It also holds the five sync control collections.
DATABASES = {
    "default": mongo_database(
        "CAMPUS_A_URI", "mongodb://127.0.0.1:27017", "CAMPUS_A_DB", "campus_a"
    ),
    "campus_b": mongo_database(
        "CAMPUS_B_URI", "mongodb://127.0.0.1:27017", "CAMPUS_B_DB", "campus_b"
    ),
}
DATABASE_ROUTERS = ["config.routers.CampusRouter"]
# Both campuses use the same collection names, but in different databases.
SILENCED_SYSTEM_CHECKS = ["models.W035"]
DEFAULT_AUTO_FIELD = "django_mongodb_backend.fields.ObjectIdAutoField"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Beirut"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
