import os
import shutil
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from config.env import (
    BACKUP_DATABASE_USERNAME,
    MIGRATION_DATABASE_USERNAME,
    RUNTIME_DATABASE_USERNAME,
    read_bool,
    read_csv,
    read_database_url,
    validate_database_role,
)
from scripts.migrate import prepare_migration_environment


class DatabaseEnvironmentTests(SimpleTestCase):
    def test_debug_parser_accepts_only_boolean_values(self):
        with patch.dict(os.environ, {"TEST_DEBUG_SETTING": " TrUe "}):
            self.assertTrue(read_bool("TEST_DEBUG_SETTING", False))

        with patch.dict(os.environ, {"TEST_DEBUG_SETTING": "yes"}):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "TEST_DEBUG_SETTING must be either 'true' or 'false'.",
            ):
                read_bool("TEST_DEBUG_SETTING", False)

    def test_production_database_requires_verified_tls(self):
        database_url = (
            f"postgresql://{RUNTIME_DATABASE_USERNAME}@localhost/pocket_notes"
        )
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": database_url,
                "DATABASE_SSLMODE": "require",
                "DATABASE_SSLROOTCERT": "",
            },
        ):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "Production requires DATABASE_SSLMODE=verify-full.",
            ):
                read_database_url(debug=False)

        with tempfile.TemporaryDirectory() as temp_dir:
            cert_path = Path(temp_dir) / "ca.crt"
            default_cafile = ssl.get_default_verify_paths().cafile
            cert_sources = [
                Path(default_cafile) if default_cafile else None,
                Path("/etc/ssl/certs/ca-certificates.crt"),
                Path("/etc/pki/tls/certs/ca-bundle.crt"),
            ]
            source = next(
                (path for path in cert_sources if path and path.is_file()), None
            )
            if source is None:
                self.skipTest(
                    "No system CA bundle is available for a valid certificate fixture."
                )
            shutil.copyfile(source, cert_path)
            with patch.dict(
                os.environ,
                {
                    "DATABASE_URL": database_url + "?sslmode=disable",
                    "DATABASE_SSLMODE": "verify-full",
                    "DATABASE_SSLROOTCERT": str(cert_path),
                },
            ):
                database = read_database_url(debug=False)

        self.assertEqual(database["OPTIONS"]["sslmode"], "verify-full")
        self.assertEqual(database["OPTIONS"]["sslrootcert"], str(cert_path))

    def test_database_url_is_required_instead_of_falling_back_to_sqlite(self):
        with patch.dict(os.environ):
            os.environ.pop("DATABASE_URL", None)
            os.environ["BACKUP_DATABASE_URL"] = "postgresql://backup@db/notes"
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "DATABASE_URL is required; SQLite is not a supported fallback.",
            ):
                read_database_url(debug=True)

    def test_database_url_must_use_postgresql(self):
        with patch.dict(
            os.environ,
            {"DATABASE_URL": "sqlite:///local.sqlite3", "DATABASE_SSLMODE": "disable"},
        ):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "DATABASE_URL must use PostgreSQL; SQLite is not supported.",
            ):
                read_database_url(debug=True)

    def test_runtime_connection_options_are_validated_and_do_not_use_migration_url(
        self,
    ):
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": "postgresql://runtime@db.example:5432/notes",
                "MIGRATION_DATABASE_URL": "postgresql://migrator@other/notes",
                "BACKUP_DATABASE_URL": "postgresql://backup@backup/notes",
                "DATABASE_SSLMODE": "disable",
                "DATABASE_SEARCH_PATH": "pocket_notes",
                "DATABASE_CONNECT_TIMEOUT": "7",
                "DATABASE_CONN_MAX_AGE": "23",
            },
        ):
            database = read_database_url(debug=True)

        self.assertEqual(database["USER"], "runtime")
        self.assertEqual(database["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(database["CONN_MAX_AGE"], 23)
        self.assertTrue(database["CONN_HEALTH_CHECKS"])
        self.assertEqual(
            database["OPTIONS"],
            {
                "sslmode": "disable",
                "connect_timeout": 7,
                "options": "-c search_path=pocket_notes",
            },
        )

    def test_production_runtime_accepts_only_its_url_decoded_role(self):
        runtime_url = (
            "postgresql://pocket_notes_runtime%2Emvrpcuralzvuqtkjglfp@db.example/notes"
        )
        with (
            patch.dict(
                os.environ,
                {"DATABASE_URL": runtime_url, "DATABASE_SSLMODE": "verify-full"},
            ),
            patch(
                "config.env._read_database_ssl_options",
                return_value=("verify-full", "/tmp/test-ca.crt"),
            ),
        ):
            database = read_database_url(debug=False)

        self.assertEqual(database["USER"], RUNTIME_DATABASE_USERNAME)

    def test_production_runtime_rejects_migration_backup_and_other_roles(self):
        for username in (
            MIGRATION_DATABASE_USERNAME,
            BACKUP_DATABASE_USERNAME,
            "postgres",
        ):
            with self.subTest(username=username):
                database_url = f"postgresql://{username}:SAFE_TEST_MARKER@db/notes"
                with patch.dict(os.environ, {"DATABASE_URL": database_url}):
                    with self.assertRaisesMessage(
                        ImproperlyConfigured,
                        "DATABASE_URL must use its designated production "
                        "database role.",
                    ) as raised:
                        read_database_url(debug=False)
                self.assertNotIn("SAFE_TEST_MARKER", str(raised.exception))
                self.assertNotIn(database_url, str(raised.exception))

    def test_migration_role_validation_accepts_encoded_expected_username(self):
        migration_url = (
            "postgresql://pocket_notes_migrator%2Emvrpcuralzvuqtkjglfp@db/notes"
        )
        parsed = validate_database_role(
            migration_url,
            debug=False,
            expected_username=MIGRATION_DATABASE_USERNAME,
            setting_name="MIGRATION_DATABASE_URL",
        )
        self.assertEqual(parsed["USER"], MIGRATION_DATABASE_USERNAME)

    def test_migration_role_validation_rejects_runtime_backup_and_other_roles(self):
        for username in (
            RUNTIME_DATABASE_USERNAME,
            BACKUP_DATABASE_USERNAME,
            "postgres",
        ):
            with self.subTest(username=username):
                database_url = f"postgresql://{username}:SAFE_TEST_MARKER@db/notes"
                with self.assertRaisesMessage(
                    ImproperlyConfigured,
                    "MIGRATION_DATABASE_URL must use its designated production "
                    "database role.",
                ) as raised:
                    validate_database_role(
                        database_url,
                        debug=False,
                        expected_username=MIGRATION_DATABASE_USERNAME,
                        setting_name="MIGRATION_DATABASE_URL",
                    )
                self.assertNotIn("SAFE_TEST_MARKER", str(raised.exception))
                self.assertNotIn(database_url, str(raised.exception))

    def test_migration_environment_uses_migration_role_only_in_production_mode(self):
        migration_url = f"postgresql://{MIGRATION_DATABASE_USERNAME}@db/notes"
        environment = {
            "DEBUG": "false",
            "DATABASE_URL": f"postgresql://{RUNTIME_DATABASE_USERNAME}@db/notes",
            "MIGRATION_DATABASE_URL": migration_url,
        }

        prepare_migration_environment(["migrate", "--noinput"], environment)

        self.assertEqual(environment["DATABASE_URL"], migration_url)
        self.assertNotIn("MIGRATION_DATABASE_URL", environment)
        self.assertEqual(
            environment["DJANGO_SETTINGS_MODULE"], "config.migration_settings"
        )

    def test_migration_environment_keeps_local_and_ci_roles_usable(self):
        environment = {
            "DEBUG": "true",
            "MIGRATION_DATABASE_URL": "postgresql://pocket_notes@db/notes",
        }

        prepare_migration_environment(["migrate"], environment)

        self.assertEqual(
            environment["DATABASE_URL"], "postgresql://pocket_notes@db/notes"
        )

    def test_migration_environment_rejects_wrong_production_role_without_leaking_url(
        self,
    ):
        unsafe_url = (
            f"postgresql://{RUNTIME_DATABASE_USERNAME}:SAFE_TEST_MARKER@db/notes"
        )
        environment = {"DEBUG": "false", "MIGRATION_DATABASE_URL": unsafe_url}

        with self.assertRaisesMessage(
            ImproperlyConfigured,
            "MIGRATION_DATABASE_URL must use its designated production database role.",
        ) as raised:
            prepare_migration_environment(["migrate"], environment)

        self.assertNotIn("SAFE_TEST_MARKER", str(raised.exception))
        self.assertNotIn(unsafe_url, str(raised.exception))

    def test_migration_wrapper_rejects_wrong_production_role_without_leaking_url(
        self,
    ):
        unsafe_url = (
            f"postgresql://{RUNTIME_DATABASE_USERNAME}:SAFE_TEST_MARKER@db/notes"
        )
        result = subprocess.run(
            ["scripts/migrate.sh", "migrate", "--noinput"],
            env={
                **os.environ,
                "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
                "DEBUG": "false",
                "MIGRATION_DATABASE_URL": unsafe_url,
            },
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "MIGRATION_DATABASE_URL must use its designated production database role.",
            result.stderr,
        )
        self.assertNotIn("SAFE_TEST_MARKER", result.stdout + result.stderr)
        self.assertNotIn(unsafe_url, result.stdout + result.stderr)

    def test_django_test_database_uses_schema_ready_template(self):
        from django.conf import settings

        self.assertEqual(
            settings.DATABASES["default"]["TEST"]["TEMPLATE"],
            "pocket_notes_test_template",
        )

    def test_invalid_database_url_has_a_clear_configuration_error(self):
        with patch.dict(
            os.environ,
            {"DATABASE_URL": "postgresql://runtime@localhost:bad/notes"},
        ):
            with self.assertRaisesMessage(
                ImproperlyConfigured, "DATABASE_URL is invalid."
            ):
                read_database_url(debug=True)

    def test_production_requires_a_readable_ca_certificate(self):
        base_env = {
            "DATABASE_URL": f"postgresql://{RUNTIME_DATABASE_USERNAME}@localhost/notes",
            "DATABASE_SSLMODE": "verify-full",
        }
        with patch.dict(os.environ, {**base_env, "DATABASE_SSLROOTCERT": ""}):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "DATABASE_SSLROOTCERT must name a readable CA certificate "
                "in production.",
            ):
                read_database_url(debug=False)

        with patch.dict(
            os.environ,
            {**base_env, "DATABASE_SSLROOTCERT": "/path/that/does/not/exist"},
        ):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "DATABASE_SSLROOTCERT must name a readable certificate file.",
            ):
                read_database_url(debug=False)

        with tempfile.TemporaryDirectory() as temp_dir:
            invalid_cert = Path(temp_dir) / "not-a-ca.crt"
            invalid_cert.write_text("not a certificate", encoding="utf-8")
            with patch.dict(
                os.environ,
                {**base_env, "DATABASE_SSLROOTCERT": str(invalid_cert)},
            ):
                with self.assertRaisesMessage(
                    ImproperlyConfigured,
                    "DATABASE_SSLROOTCERT must name a readable certificate file.",
                ):
                    read_database_url(debug=False)

    def test_invalid_ssl_mode_is_rejected(self):
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": "postgresql://runtime@localhost/notes",
                "DATABASE_SSLMODE": "bogus",
            },
        ):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "DATABASE_SSLMODE is not a valid PostgreSQL SSL mode.",
            ):
                read_database_url(debug=True)

    def test_invalid_timeout_lifetime_and_search_path_are_rejected(self):
        for name, value, message in (
            (
                "DATABASE_CONNECT_TIMEOUT",
                "0",
                "DATABASE_CONNECT_TIMEOUT must be positive.",
            ),
            (
                "DATABASE_CONNECT_TIMEOUT",
                "soon",
                "DATABASE_CONNECT_TIMEOUT must be an integer.",
            ),
            (
                "DATABASE_CONN_MAX_AGE",
                "-1",
                "DATABASE_CONN_MAX_AGE must be non-negative.",
            ),
            (
                "DATABASE_CONN_MAX_AGE",
                "forever",
                "DATABASE_CONN_MAX_AGE must be an integer.",
            ),
            (
                "DATABASE_SEARCH_PATH",
                "public,pocket_notes",
                "DATABASE_SEARCH_PATH must be pocket_notes.",
            ),
            (
                "DATABASE_SEARCH_PATH",
                "pocket_notes;DROP SCHEMA public",
                "DATABASE_SEARCH_PATH must be pocket_notes.",
            ),
        ):
            with self.subTest(name=name, value=value):
                with patch.dict(
                    os.environ,
                    {
                        "DATABASE_URL": "postgresql://runtime@localhost/notes",
                        "DATABASE_SSLMODE": "disable",
                        name: value,
                    },
                ):
                    with self.assertRaisesMessage(ImproperlyConfigured, message):
                        read_database_url(debug=True)

    def test_migration_wrapper_requires_url_without_printing_secrets(self):
        result = subprocess.run(
            ["scripts/migrate.sh", "migrate", "--noinput"],
            env={**os.environ, "MIGRATION_DATABASE_URL": ""},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("MIGRATION_DATABASE_URL is required.", result.stderr)
        self.assertNotIn("password", result.stdout + result.stderr)

    def test_migration_wrapper_uses_override_and_unsets_migration_variable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            fake_python = Path(temp_dir) / "python"
            fake_python.write_text(
                "#!/bin/sh\n"
                '[ "$1 $2 $3" = "-m scripts.migrate migrate" ] || exit 3\n'
                '[ -n "${MIGRATION_DATABASE_URL:-}" ] || exit 4\n'
                "echo migration-wrapper-dispatched\n",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            result = subprocess.run(
                ["scripts/migrate.sh", "migrate", "--noinput"],
                env={
                    **os.environ,
                    "PATH": f"{temp_dir}:{os.environ['PATH']}",
                    "DATABASE_URL": "postgresql://runtime@db/notes",
                    "MIGRATION_DATABASE_URL": "postgresql://m@x/d",
                },
                capture_output=True,
                text=True,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("migration-wrapper-dispatched", result.stdout)
        self.assertNotIn("postgresql://m@x/d", result.stdout + result.stderr)

    def test_migration_wrapper_rejects_unrelated_commands(self):
        result = subprocess.run(
            ["scripts/migrate.sh", "check"],
            env={**os.environ, "MIGRATION_DATABASE_URL": "postgresql://unused"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("only runs migration-related", result.stderr)


class FoundationTests(TestCase):
    def test_test_database_uses_schema_ready_isolated_database(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_schema()")
            database_name, schema_name = cursor.fetchone()

        self.assertTrue(database_name.startswith("test_"), database_name)
        self.assertEqual(schema_name, "pocket_notes")

    def test_homepage_renders_placeholder(self):
        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your notes, in one quiet place.")

    def test_health_is_successful_and_database_independent(self):
        with self.assertNumQueries(0):
            response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")
        self.assertEqual(response["Content-Type"], "text/plain")

    def test_csv_environment_values_are_trimmed_and_empty_values_ignored(self):
        with patch.dict(os.environ, {"TEST_CSV_SETTING": " one, , two "}):
            self.assertEqual(read_csv("TEST_CSV_SETTING"), ["one", "two"])
