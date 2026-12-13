import argparse
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from config.database_roles import APPLICATION_SCHEMA, BACKUP_DATABASE_USERNAME

POOLER_HOST_SUFFIX = ".pooler.supabase.com"
POSTGRES_PORT = 5432
AGE_FILE_HEADER = b"age-encryption.org/v1\n"


class BackupError(Exception):
    pass


@dataclass(frozen=True)
class BackupConnection:
    host: str
    port: int
    username: str
    database: str
    password: str
    ca_certificate: Path


def _read_connection(environ):
    database_url = environ.get("BACKUP_DATABASE_URL", "").strip()
    if not database_url:
        raise BackupError("BACKUP_DATABASE_URL is required.")

    try:
        parsed = urlsplit(database_url)
        if "?" in database_url or "#" in database_url:
            raise BackupError(
                "BACKUP_DATABASE_URL must not contain query parameters or a fragment."
            )
        username = unquote(parsed.username or "")
        password = unquote(parsed.password or "")
        host = parsed.hostname or ""
        parsed_port = parsed.port
        port = POSTGRES_PORT if parsed_port is None else parsed_port
        database = unquote(parsed.path.lstrip("/"))
    except BackupError:
        raise
    except ValueError:
        raise BackupError("BACKUP_DATABASE_URL is invalid.") from None

    if parsed.scheme not in {"postgres", "postgresql"}:
        raise BackupError("BACKUP_DATABASE_URL must use PostgreSQL.")
    if username != BACKUP_DATABASE_USERNAME:
        raise BackupError(
            "BACKUP_DATABASE_URL must use the dedicated backup database role."
        )
    if not password or not host or not database:
        raise BackupError("BACKUP_DATABASE_URL is incomplete.")
    if database != "postgres":
        raise BackupError(
            "BACKUP_DATABASE_URL must target the Supabase postgres database."
        )
    if any(
        "\n" in value or "\r" in value or "\0" in value
        for value in (host, username, password, database)
    ):
        raise BackupError("BACKUP_DATABASE_URL contains an invalid connection field.")
    if not host.endswith(POOLER_HOST_SUFFIX) or port != POSTGRES_PORT:
        raise BackupError(
            "BACKUP_DATABASE_URL must use the Supabase Session Pooler on port 5432."
        )

    certificate_value = environ.get("DATABASE_SSLROOTCERT", "").strip()
    certificate = Path(certificate_value).expanduser() if certificate_value else None
    if certificate is None or not certificate.is_file():
        raise BackupError("DATABASE_SSLROOTCERT must name the Supabase CA certificate.")

    return BackupConnection(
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
    safe_keys = ("PATH", "TMPDIR")
    return {key: environ[key] for key in safe_keys if environ.get(key) is not None}


def _postgres_command_environment(environ, connection, passfile):
    command_environment = _system_command_environment(environ)
    command_environment.update(
        {
            "PGPASSFILE": str(passfile),
            "PGSSLMODE": "verify-full",
            "PGSSLROOTCERT": str(connection.ca_certificate),
            "PGCONNECT_TIMEOUT": "10",
            "PGAPPNAME": "pocket_notes_backup",
            "PGHOST": connection.host,
            "PGPORT": str(connection.port),
            "PGUSER": connection.username,
            "PGDATABASE": connection.database,
        }
    )
    return command_environment


def _run_command(args, *, environment, stage, stdout=subprocess.DEVNULL):
    try:
        return subprocess.run(
            args,
            check=True,
            env=environment,
            stdout=stdout,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        raise BackupError(f"{stage} failed.") from None


def _require_tool_version(name, expected_major, *, environment):
    result = _run_command(
        [name, "--version"],
        environment=environment,
        stage=f"Checking {name}",
        stdout=subprocess.PIPE,
    )
    version = f"{result.stdout or b''} {result.stderr or b''}"
    if not re.search(rf"\b{expected_major}\.\d+\b", version):
        raise BackupError(f"{name} must be PostgreSQL client version {expected_major}.")


def create_backup(*, output_dir="backups", environ=None):
    environ = os.environ if environ is None else environ
    connection = _read_connection(environ)
    recipient = environ.get("AGE_RECIPIENT", "").strip()
    if not recipient:
        raise BackupError("AGE_RECIPIENT is required.")
    if not recipient.startswith("age1"):
        raise BackupError("AGE_RECIPIENT must be an age public recipient.")

    output_directory = Path(output_dir).expanduser().resolve()
    repository_root = Path(__file__).resolve().parents[1]
    public_directories = (
        repository_root / "static",
        repository_root / "staticfiles",
        repository_root / "media",
        repository_root / "notes" / "static",
    )
    if any(
        output_directory == public_directory.resolve()
        or public_directory.resolve() in output_directory.parents
        for public_directory in public_directories
    ):
        raise BackupError("Backup output cannot be stored in a public asset directory.")
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise BackupError("Unable to prepare the backup output directory.") from None

    command_environment = _system_command_environment(environ)

    temp_parent = environ.get("TMPDIR") or None
    timestamp = datetime.now(UTC)
    final_archive = output_directory / (
        f"pocket-notes-{timestamp:%Y%m%dT%H%M%SZ}.pgdump.age"
    )
    if final_archive.exists():
        raise BackupError("An encrypted backup with this timestamp already exists.")

    encrypted_partial = None
    try:
        with tempfile.TemporaryDirectory(
            prefix="pocket-notes-backup-", dir=temp_parent
        ) as temporary_directory:
            temporary_path = Path(temporary_directory)
            temporary_path.chmod(0o700)
            archive = temporary_path / "pocket_notes.pgdump"
            passfile = temporary_path / ".pgpass"
            passfile.write_text(
                ":".join(
                    _pgpass_escape(field)
                    for field in (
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
            postgres_environment = _postgres_command_environment(
                command_environment, connection, passfile
            )
            _require_tool_version("pg_dump", 17, environment=command_environment)
            _require_tool_version("pg_restore", 17, environment=command_environment)
            _run_command(
                ["age", "--version"],
                environment=command_environment,
                stage="Checking age",
                stdout=subprocess.PIPE,
            )
            _run_command(
                [
                    "pg_dump",
                    "--no-password",
                    "--format=custom",
                    "--schema",
                    APPLICATION_SCHEMA,
                    "--no-owner",
                    "--no-privileges",
                    "--file",
                    str(archive),
                ],
                environment=postgres_environment,
                stage="pg_dump",
            )
            if not archive.is_file() or archive.stat().st_size == 0:
                raise BackupError("pg_dump produced no archive.")

            _run_command(
                ["pg_restore", "--list", str(archive)],
                environment=command_environment,
                stage="Archive validation",
            )

            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=".pocket-notes-",
                suffix=".age.partial",
                dir=output_directory,
                delete=False,
            ) as encrypted_file:
                encrypted_partial = Path(encrypted_file.name)
                os.chmod(encrypted_file.name, 0o600)
                _run_command(
                    ["age", "--encrypt", "--recipient", recipient, str(archive)],
                    environment=command_environment,
                    stage="Encryption",
                    stdout=encrypted_file,
                )
            if encrypted_partial.stat().st_size == 0:
                raise BackupError("age produced no encrypted archive.")
            with encrypted_partial.open("rb") as encrypted_file:
                if encrypted_file.read(len(AGE_FILE_HEADER)) != AGE_FILE_HEADER:
                    raise BackupError("age output is not a valid encrypted archive.")
            os.link(encrypted_partial, final_archive)
            encrypted_partial.unlink()
            encrypted_partial = None
    except OSError:
        raise BackupError("Backup file handling failed.") from None
    finally:
        if encrypted_partial is not None:
            encrypted_partial.unlink(missing_ok=True)

    return final_archive


def main(argv=None, *, environ=None):
    parser = argparse.ArgumentParser(
        description="Create an encrypted Pocket Notes backup."
    )
    parser.add_argument(
        "--output-dir",
        default="backups",
        help="Directory for the encrypted archive (default: backups).",
    )
    args = parser.parse_args(argv)
    try:
        archive = create_backup(output_dir=args.output_dir, environ=environ)
    except BackupError as exc:
        print(f"Backup failed: {exc}", file=sys.stderr)
        return 1

    print(f"Encrypted backup created: {archive.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
