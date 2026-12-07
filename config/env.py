import os
import re
import ssl
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

APPLICATION_SCHEMA = "pocket_notes"
RUNTIME_DATABASE_USERNAME = "pocket_notes_runtime.mvrpcuralzvuqtkjglfp"
MIGRATION_DATABASE_USERNAME = "pocket_notes_migrator.mvrpcuralzvuqtkjglfp"
BACKUP_DATABASE_USERNAME = "pocket_notes_backup.mvrpcuralzvuqtkjglfp"
VALID_SSL_MODES = {
    "disable",
    "allow",
    "prefer",
    "require",
    "verify-ca",
    "verify-full",
}


def read_bool(name, default, *, environ=None):
    environment = os.environ if environ is None else environ
    value = environment.get(name, str(default)).strip().lower()
    if value not in {"true", "false"}:
        raise ImproperlyConfigured(f"{name} must be either 'true' or 'false'.")
    return value == "true"


def read_csv(name):
    return [
        value.strip() for value in os.environ.get(name, "").split(",") if value.strip()
    ]


def _read_positive_int(name, default, *, allow_zero=False):
    value = os.environ.get(name, str(default)).strip()
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be an integer.") from exc
    if parsed < 0 or (parsed == 0 and not allow_zero):
        qualifier = "non-negative" if allow_zero else "positive"
        raise ImproperlyConfigured(f"{name} must be {qualifier}.")
    return parsed


def _read_database_ssl_options(debug):
    sslmode = os.environ.get("DATABASE_SSLMODE", "verify-full").strip().lower()
    if sslmode not in VALID_SSL_MODES:
        raise ImproperlyConfigured(
            "DATABASE_SSLMODE is not a valid PostgreSQL SSL mode."
        )
    if not debug and sslmode != "verify-full":
        raise ImproperlyConfigured("Production requires DATABASE_SSLMODE=verify-full.")

    cert_value = os.environ.get("DATABASE_SSLROOTCERT", "").strip()
    cert_path = Path(cert_value).expanduser() if cert_value else None
    if not debug and cert_path is None:
        raise ImproperlyConfigured(
            "DATABASE_SSLROOTCERT must name a readable CA certificate in production."
        )
    if cert_path is not None:
        try:
            if not cert_path.is_file():
                raise OSError
            with cert_path.open("rb"):
                ssl.create_default_context(cafile=str(cert_path))
        except (OSError, ssl.SSLError) as exc:
            raise ImproperlyConfigured(
                "DATABASE_SSLROOTCERT must name a readable certificate file."
            ) from exc

    return sslmode, str(cert_path) if cert_path else None


def parse_database_url(database_url, setting_name):
    try:
        database = dj_database_url.parse(database_url)
    except (TypeError, ValueError, dj_database_url.UnknownSchemeError) as exc:
        raise ImproperlyConfigured(f"{setting_name} is invalid.") from exc
    if database["ENGINE"] != "django.db.backends.postgresql":
        raise ImproperlyConfigured(
            f"{setting_name} must use PostgreSQL; SQLite is not supported."
        )
    return database


def validate_database_role(database_url, *, debug, expected_username, setting_name):
    database = parse_database_url(database_url, setting_name)
    if not debug and database["USER"] != expected_username:
        raise ImproperlyConfigured(
            f"{setting_name} must use its designated production database role."
        )
    return database


def read_database_url(debug, *, expected_username=RUNTIME_DATABASE_USERNAME):
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise ImproperlyConfigured(
            "DATABASE_URL is required; SQLite is not a supported fallback."
        )

    database = validate_database_role(
        database_url,
        debug=debug,
        expected_username=expected_username,
        setting_name="DATABASE_URL",
    )

    schema = os.environ.get("DATABASE_SEARCH_PATH", APPLICATION_SCHEMA).strip()
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema) or schema != APPLICATION_SCHEMA:
        raise ImproperlyConfigured(
            f"DATABASE_SEARCH_PATH must be {APPLICATION_SCHEMA}."
        )

    connect_timeout = _read_positive_int("DATABASE_CONNECT_TIMEOUT", 10)
    conn_max_age = _read_positive_int("DATABASE_CONN_MAX_AGE", 60, allow_zero=True)
    sslmode, sslrootcert = _read_database_ssl_options(debug)

    database["OPTIONS"] = {
        "sslmode": sslmode,
        "connect_timeout": connect_timeout,
        "options": f"-c search_path={schema}",
    }
    if sslrootcert:
        database["OPTIONS"]["sslrootcert"] = sslrootcert
    database["CONN_MAX_AGE"] = conn_max_age
    database["CONN_HEALTH_CHECKS"] = True
    return database
