"""Run a harmless PostgreSQL query to keep a Supabase Free project active."""

import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

KEEPALIVE_ROLE_NAME = "pocket_notes_keepalive"
EXPECTED_PROJECT_REF = "mvrpcuralzvuqtkjglfp"
EXPECTED_DATABASE_USERNAME = f"{KEEPALIVE_ROLE_NAME}.{EXPECTED_PROJECT_REF}"
EXPECTED_DATABASE_HOST = "aws-0-ap-southeast-1.pooler.supabase.com"
EXPECTED_DATABASE_PORT = 5432
EXPECTED_DATABASE_NAME = "postgres"
QUERY = "SELECT 1;"


class KeepaliveError(Exception):
    """A safe-to-display keep-alive failure."""


@dataclass(frozen=True)
class KeepaliveConnection:
    host: str
    port: int
    username: str
    database: str
    password: str
    ca_certificate: Path


def _read_connection(environ):
    database_url = environ.get("KEEPALIVE_DATABASE_URL", "").strip()
    if not database_url:
        raise KeepaliveError("KEEPALIVE_DATABASE_URL is required.")

    configured_username = environ.get("KEEPALIVE_DATABASE_USERNAME", "").strip()
    configured_host = environ.get("KEEPALIVE_DATABASE_HOST", "").strip()
    configured_port = environ.get("KEEPALIVE_DATABASE_PORT", "").strip()
    configured_database = environ.get("KEEPALIVE_DATABASE_NAME", "").strip()
    if not all(
        (configured_username, configured_host, configured_port, configured_database)
    ):
        raise KeepaliveError("Keep-alive endpoint configuration is incomplete.")
    if (
        configured_username != EXPECTED_DATABASE_USERNAME
        or configured_host != EXPECTED_DATABASE_HOST
        or configured_port != str(EXPECTED_DATABASE_PORT)
        or configured_database != EXPECTED_DATABASE_NAME
    ):
        raise KeepaliveError("Keep-alive endpoint configuration is not approved.")

    try:
        parsed = urlsplit(database_url)
        if "?" in database_url or "#" in database_url:
            raise KeepaliveError(
                "KEEPALIVE_DATABASE_URL must not contain query parameters "
                "or a fragment."
            )
        username = unquote(parsed.username or "")
        password = unquote(parsed.password or "")
        host = parsed.hostname or ""
        port = parsed.port
        database = unquote(parsed.path.lstrip("/"))
    except KeepaliveError:
        raise
    except ValueError:
        raise KeepaliveError("KEEPALIVE_DATABASE_URL is invalid.") from None

    if parsed.scheme not in {"postgres", "postgresql"}:
        raise KeepaliveError("KEEPALIVE_DATABASE_URL must use PostgreSQL.")
    if username != configured_username:
        raise KeepaliveError(
            "KEEPALIVE_DATABASE_URL must use the dedicated keep-alive database role."
        )
    if not password or not host or not database:
        raise KeepaliveError("KEEPALIVE_DATABASE_URL is incomplete.")
    if database != configured_database:
        raise KeepaliveError(
            "KEEPALIVE_DATABASE_URL must target the Supabase postgres database."
        )
    if any(
        "\n" in value or "\r" in value or "\0" in value
        for value in (
            host,
            username,
            password,
            database,
        )
    ):
        raise KeepaliveError("KEEPALIVE_DATABASE_URL contains an invalid field.")
    if host != configured_host:
        raise KeepaliveError(
            "KEEPALIVE_DATABASE_URL must use the configured Supabase "
            "Session Pooler host."
        )
    if port != int(configured_port):
        raise KeepaliveError(
            "KEEPALIVE_DATABASE_URL must use the Supabase Session Pooler on port 5432."
        )

    certificate_value = environ.get("DATABASE_SSLROOTCERT", "").strip()
    certificate = Path(certificate_value) if certificate_value else None
    if certificate is None or not certificate.is_file():
        raise KeepaliveError(
            "DATABASE_SSLROOTCERT must name the Supabase CA certificate."
        )

    return KeepaliveConnection(
        host=host,
        port=port,
        username=username,
        database=database,
        password=password,
        ca_certificate=certificate,
    )


def _pgpass_escape(value):
    return value.replace("\\", "\\\\").replace(":", "\\:")


def _system_command_environment(environ):
    return {
        key: environ[key] for key in ("PATH", "TMPDIR") if environ.get(key) is not None
    }


def _run_query(connection, environ):
    temporary_parent = environ.get("TMPDIR") or None
    try:
        with tempfile.TemporaryDirectory(
            prefix="pocket-notes-keepalive-", dir=temporary_parent
        ) as temporary_directory:
            directory = Path(temporary_directory)
            directory.chmod(0o700)
            passfile = directory / ".pgpass"
            passfile.write_text(
                ":".join(
                    _pgpass_escape(value)
                    for value in (
                        connection.host,
                        str(connection.port),
                        connection.database,
                        connection.username,
                        connection.password,
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            passfile.chmod(0o600)

            child_environment = _system_command_environment(environ)
            child_environment.update(
                {
                    "PGPASSFILE": str(passfile),
                    "PGSSLMODE": "verify-full",
                    "PGGSSENCMODE": "disable",
                    "PGSSLROOTCERT": str(connection.ca_certificate),
                    "PGCONNECT_TIMEOUT": "5",
                    "PGAPPNAME": "pocket_notes_keepalive",
                    "PGHOST": connection.host,
                    "PGPORT": str(connection.port),
                    "PGUSER": connection.username,
                    "PGDATABASE": connection.database,
                }
            )
            try:
                result = subprocess.run(
                    [
                        "psql",
                        "--no-password",
                        "-X",
                        "-A",
                        "-t",
                        "-v",
                        "ON_ERROR_STOP=1",
                        "-c",
                        QUERY,
                    ],
                    check=True,
                    env=child_environment,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=15,
                )
            except subprocess.TimeoutExpired:
                raise KeepaliveError("Database query timed out.") from None
            except (OSError, subprocess.CalledProcessError):
                raise KeepaliveError("Database connection or query failed.") from None
            if (result.stdout or "").strip() != "1":
                raise KeepaliveError("Database query returned an unexpected result.")
    except KeepaliveError:
        raise
    except OSError:
        raise KeepaliveError(
            "Unable to prepare temporary database credentials."
        ) from None


def run_keepalive(*, environ=None):
    environ = os.environ if environ is None else environ
    connection = _read_connection(environ)
    _run_query(connection, environ)


def main(*, environ=None):
    try:
        run_keepalive(environ=environ)
    except KeepaliveError as exc:
        print(f"Keep-alive failed: {exc}", file=sys.stderr)
        return 1
    print("Keep-alive query succeeded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
