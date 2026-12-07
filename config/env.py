import os

import dj_database_url
from django.core.exceptions import ImproperlyConfigured


def read_bool(name, default):
    value = os.environ.get(name, str(default)).strip().lower()
    if value not in {"true", "false"}:
        raise ImproperlyConfigured(f"{name} must be either 'true' or 'false'.")
    return value == "true"


def read_csv(name):
    return [
        value.strip() for value in os.environ.get(name, "").split(",") if value.strip()
    ]


def read_database_url(debug):
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise ImproperlyConfigured(
            "DATABASE_URL is required; SQLite is not a supported fallback."
        )

    try:
        database = dj_database_url.parse(database_url, conn_max_age=600)
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured("DATABASE_URL is invalid.") from exc

    if database["ENGINE"] != "django.db.backends.postgresql":
        raise ImproperlyConfigured(
            "DATABASE_URL must use PostgreSQL; SQLite is not supported."
        )
    if not debug and database.get("OPTIONS", {}).get("sslmode") != "verify-full":
        raise ImproperlyConfigured(
            "Production DATABASE_URL must include sslmode=verify-full."
        )
    return database
