import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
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

    def test_homepage_requires_authentication(self):
        response = self.client.get(reverse("home"), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('home')}")
        self.assertContains(response, "Sign in")

    def test_health_is_accessible_without_authentication(self):
        response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")

    def test_authenticated_private_page_is_not_cacheable(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(
            username="owner", password="a-long-test-password"
        )
        self.client.force_login(user)
        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Cache-Control"],
            "max-age=0, no-cache, no-store, must-revalidate, private",
        )

    def test_login_success_and_safe_next_redirect(self):
        from django.contrib.auth import get_user_model

        get_user_model().objects.create_user(
            username="owner", password="a-long-test-password"
        )
        response = self.client.post(
            reverse("login"),
            {
                "username": "owner",
                "password": "a-long-test-password",
                "next": reverse("home"),
            },
        )

        self.assertRedirects(response, reverse("home"))
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)

    def test_external_login_redirect_is_rejected(self):
        from django.contrib.auth import get_user_model

        get_user_model().objects.create_user(
            username="owner", password="a-long-test-password"
        )
        response = self.client.post(
            reverse("login"),
            {
                "username": "owner",
                "password": "a-long-test-password",
                "next": "https://attacker.example/",
            },
        )

        self.assertRedirects(response, reverse("home"))

    def test_invalid_credentials_do_not_authenticate(self):
        from django.contrib.auth import get_user_model

        get_user_model().objects.create_user(
            username="owner", password="a-long-test-password"
        )
        response = self.client.post(
            reverse("login"), {"username": "owner", "password": "wrong"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "username or password was incorrect")
        self.assertEqual(self.client.get(reverse("home")).status_code, 302)

    def test_logout_is_post_only_and_clears_authentication(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(
            username="owner", password="a-long-test-password"
        )
        self.client.force_login(user)

        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        response = self.client.post(reverse("logout"))

        self.assertRedirects(response, reverse("login"))
        self.assertEqual(self.client.get(reverse("home")).status_code, 302)

    def test_login_and_logout_enforce_csrf(self):
        from django.contrib.auth import get_user_model

        get_user_model().objects.create_user(
            username="owner", password="a-long-test-password"
        )
        client = self.client_class(enforce_csrf_checks=True)
        client.get(reverse("login"))

        self.assertEqual(
            client.post(
                reverse("login"),
                {"username": "owner", "password": "a-long-test-password"},
            ).status_code,
            403,
        )
        client.force_login(get_user_model().objects.get(username="owner"))
        token_response = client.get(reverse("login"))
        token = (
            re.search(
                rb'name="csrfmiddlewaretoken" value="([^"]+)"', token_response.content
            )
            .group(1)
            .decode()
        )
        self.assertEqual(client.post(reverse("logout")).status_code, 403)
        self.assertEqual(
            client.post(reverse("logout"), {"csrfmiddlewaretoken": token}).status_code,
            302,
        )

    def test_axes_successful_login_resets_username_failures(self):
        from django.contrib.auth import get_user_model

        get_user_model().objects.create_user(
            username="owner", password="a-long-test-password"
        )
        login_url = reverse("login")
        for _ in range(4):
            self.client.post(login_url, {"username": "owner", "password": "wrong"})
        success = self.client.post(
            login_url, {"username": "owner", "password": "a-long-test-password"}
        )
        self.assertRedirects(success, reverse("home"))
        self.client.logout()

        for _ in range(4):
            self.client.post(login_url, {"username": "owner", "password": "wrong"})
        success = self.client.post(
            login_url, {"username": "owner", "password": "a-long-test-password"}
        )
        self.assertRedirects(success, reverse("home"))

    def test_axes_locks_by_username_after_five_failures(self):
        from django.contrib.auth import get_user_model

        user_model = get_user_model()
        user_model.objects.create_user(
            username="owner", password="a-long-test-password"
        )
        user_model.objects.create_user(
            username="another-owner", password="another-test-password"
        )
        login_url = reverse("login")

        for _ in range(5):
            self.client.post(login_url, {"username": "owner", "password": "wrong"})
        locked = self.client.post(
            login_url, {"username": "owner", "password": "a-long-test-password"}
        )
        self.assertEqual(locked.status_code, 429)

        unaffected = self.client.post(
            login_url,
            {"username": "another-owner", "password": "another-test-password"},
        )
        self.assertRedirects(unaffected, reverse("home"))

    def test_health_is_successful_and_database_independent(self):
        with self.assertNumQueries(0):
            response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")
        self.assertEqual(response["Content-Type"], "text/plain")

    def test_csv_environment_values_are_trimmed_and_empty_values_ignored(self):
        with patch.dict(os.environ, {"TEST_CSV_SETTING": " one, , two "}):
            self.assertEqual(read_csv("TEST_CSV_SETTING"), ["one", "two"])


class NoteModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth import get_user_model

        cls.owner = get_user_model().objects.create_user(username="note-owner")

    def test_note_creation_uses_uuid_defaults_and_allows_empty_body(self):
        import uuid

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="A note")

        self.assertIsInstance(note.id, uuid.UUID)
        self.assertEqual(note.owner, self.owner)
        self.assertEqual(note.title, "A note")
        self.assertEqual(note.body, "")
        self.assertEqual(note.version, 1)
        self.assertIsNotNone(note.created_at)
        self.assertIsNotNone(note.updated_at)

    def test_owner_is_required_and_related_to_django_user_model(self):
        from django.contrib.auth import get_user_model
        from django.core.exceptions import ValidationError

        from notes.models import Note

        note = Note(title="A note")
        with self.assertRaises(ValidationError) as raised:
            note.full_clean()

        self.assertIn("owner", raised.exception.message_dict)
        self.assertIs(
            Note._meta.get_field("owner").remote_field.model, get_user_model()
        )

    def test_title_is_trimmed_and_required_and_has_a_200_character_limit(self):
        from django.core.exceptions import ValidationError

        from notes.models import Note

        note = Note(owner=self.owner, title="  A note  ")
        note.full_clean()
        self.assertEqual(note.title, "A note")

        for title in ("   ", "\t", "\n", "\r", "t" * 201):
            with self.subTest(title_length=len(title)):
                note = Note(owner=self.owner, title=title)
                with self.assertRaises(ValidationError):
                    note.full_clean()

    def test_database_rejects_whitespace_only_titles_and_invalid_note_values(self):
        from django.db import IntegrityError, transaction

        from notes.models import Note

        invalid_notes = (
            ("empty title", {"title": ""}),
            ("space-only title", {"title": "   "}),
            ("tab-only title", {"title": "\t"}),
            ("newline-only title", {"title": "\n"}),
            ("carriage-return-only title", {"title": "\r"}),
            ("oversized body", {"title": "A note", "body": "b" * 100_001}),
            ("zero version", {"title": "A note", "version": 0}),
            ("negative version", {"title": "A note", "version": -1}),
            ("null owner", {"owner": None, "title": "A note"}),
        )
        for case, values in invalid_notes:
            with self.subTest(case=case):
                note_values = {"owner": self.owner, **values}
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Note.objects.create(**note_values)

    def test_database_rejects_a_title_longer_than_200_characters(self):
        from django.db import DataError, transaction

        from notes.models import Note

        with self.assertRaises(DataError), transaction.atomic():
            Note.objects.create(owner=self.owner, title="t" * 201)

    def test_deleting_an_owner_only_deletes_their_notes(self):
        from django.contrib.auth import get_user_model

        from notes.models import Note

        another_owner = get_user_model().objects.create_user(username="another-owner")
        owned_note = Note.objects.create(owner=self.owner, title="Owner note")
        another_note = Note.objects.create(owner=another_owner, title="Other note")

        self.owner.delete()

        self.assertFalse(Note.objects.filter(pk=owned_note.pk).exists())
        self.assertTrue(Note.objects.filter(pk=another_note.pk).exists())

    def test_timestamps_are_server_managed_and_updated_at_advances_on_save(self):
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch

        from notes.models import Note

        created = datetime(2026, 1, 1, tzinfo=timezone.utc)
        updated = created + timedelta(minutes=1)
        with patch(
            "django.db.models.fields.timezone.now",
            side_effect=[created, created, updated],
        ):
            note = Note.objects.create(owner=self.owner, title="A note")
            note.title = "Updated note"
            note.save()

        self.assertEqual(note.created_at, created)
        self.assertEqual(note.updated_at, updated)

    def test_list_index_orders_each_owner_by_updated_time(self):
        from notes.models import Note

        index = next(
            index
            for index in Note._meta.indexes
            if index.name == "notes_owner_updated_idx"
        )
        self.assertEqual(index.fields, ["owner", "-updated_at"])


class NoteExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth import get_user_model

        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="export-owner")
        cls.other_owner = user_model.objects.create_user(username="export-other")

    def setUp(self):
        self.client.force_login(self.owner)

    def test_export_requires_authentication(self):
        from django.test import Client
        from django.urls import reverse

        response = Client().get(reverse("note_export"))

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('note_export')}",
        )

    def test_export_is_owner_scoped_and_has_stable_schema_and_order(self):
        from datetime import datetime, timezone
        from unittest.mock import patch

        from django.urls import reverse

        from notes.models import Note

        tied_first = Note.objects.create(
            id="00000000-0000-0000-0000-000000000001",
            owner=self.owner,
            title="Café 📝",
            body="First line\n第二行\n🙂",
            version=3,
        )
        tied_last = Note.objects.create(
            id="00000000-0000-0000-0000-000000000002",
            owner=self.owner,
            title="Tie breaker",
            body="Same update time",
        )
        older = Note.objects.create(
            id="00000000-0000-0000-0000-000000000003",
            owner=self.owner,
            title="Older note",
        )
        foreign = Note.objects.create(
            owner=self.other_owner,
            title="Do not export",
            body="Private to another user",
        )
        created_at = datetime(2026, 2, 3, 4, 5, tzinfo=timezone.utc)
        tied_update = datetime(2026, 2, 5, 4, 5, tzinfo=timezone.utc)
        old_update = datetime(2026, 2, 4, 4, 5, tzinfo=timezone.utc)
        Note.objects.filter(pk=tied_first.pk).update(
            created_at=created_at, updated_at=tied_update
        )
        Note.objects.filter(pk=tied_last.pk).update(
            created_at=created_at, updated_at=tied_update
        )
        Note.objects.filter(pk=older.pk).update(
            created_at=created_at, updated_at=old_update
        )
        Note.objects.filter(pk=foreign.pk).update(
            created_at=created_at, updated_at=tied_update
        )
        exported_at = datetime(2026, 2, 6, 7, 8, 9, tzinfo=timezone.utc)

        with patch("notes.views.timezone.now", return_value=exported_at):
            response = self.client.get(reverse("note_export"))

        payload = response.json()
        self.assertEqual(
            set(payload), {"format", "format_version", "exported_at", "notes"}
        )
        self.assertEqual(payload["format"], "pocket-notes-export")
        self.assertEqual(payload["format_version"], 1)
        self.assertEqual(payload["exported_at"], "2026-02-06T07:08:09Z")
        self.assertEqual(
            [note["id"] for note in payload["notes"]],
            [str(tied_last.pk), str(tied_first.pk), str(older.pk)],
        )

        exported_note = payload["notes"][1]
        self.assertEqual(
            set(exported_note),
            {"id", "title", "body", "created_at", "updated_at"},
        )
        self.assertEqual(exported_note["id"], str(tied_first.pk))
        self.assertEqual(exported_note["title"], "Café 📝")
        self.assertEqual(exported_note["body"], "First line\n第二行\n🙂")
        self.assertEqual(exported_note["created_at"], "2026-02-03T04:05:00Z")
        self.assertEqual(exported_note["updated_at"], "2026-02-05T04:05:00Z")
        self.assertNotIn("Do not export", response.content.decode("utf-8"))
        self.assertNotIn("owner", exported_note)
        self.assertNotIn("version", exported_note)
        self.assertIn("Café 📝".encode("utf-8"), response.content)

    def test_empty_export_has_expected_download_headers(self):
        from datetime import datetime, timezone
        from unittest.mock import patch

        from django.urls import reverse

        exported_at = datetime(2026, 12, 13, 10, 11, 12, tzinfo=timezone.utc)
        with patch("notes.views.timezone.now", return_value=exported_at):
            response = self.client.get(reverse("note_export"))

        self.assertEqual(response.json()["notes"], [])
        self.assertEqual(
            response["Content-Disposition"],
            'attachment; filename="pocket-notes-2026-12-13.json"',
        )
        self.assertEqual(response["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(
            response["Cache-Control"],
            "max-age=0, no-cache, no-store, must-revalidate, private",
        )

    def test_notes_list_has_an_export_link(self):
        from django.urls import reverse

        response = self.client.get(reverse("note_list"))

        self.assertContains(
            response,
            f'href="{reverse("note_export")}">Export notes</a>',
        )


class NoteCRUDTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth import get_user_model

        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="crud-owner")
        cls.other_owner = user_model.objects.create_user(username="crud-other-owner")

    def setUp(self):
        self.client.force_login(self.owner)

    def test_empty_list_shows_an_empty_state(self):
        from django.urls import reverse

        response = self.client.get(reverse("note_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No notes yet")
        self.assertEqual(list(response.context["notes"]), [])

    def test_list_shows_only_owner_notes_in_recently_updated_order(self):
        from datetime import timedelta

        from django.urls import reverse
        from django.utils import timezone

        from notes.models import Note

        older = Note.objects.create(owner=self.owner, title="Older note")
        newer = Note.objects.create(owner=self.owner, title="Newer note")
        foreign = Note.objects.create(owner=self.other_owner, title="Private note")
        now = timezone.now()
        Note.objects.filter(pk=older.pk).update(updated_at=now)
        Note.objects.filter(pk=newer.pk).update(updated_at=now + timedelta(seconds=1))

        response = self.client.get(reverse("note_list"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["notes"]), [newer, older])
        self.assertNotContains(response, foreign.title)

    def test_create_assigns_owner_and_ignores_forged_model_fields(self):
        from django.urls import reverse

        from notes.forms import NoteForm
        from notes.models import Note

        response = self.client.post(
            reverse("note_create"),
            {
                "title": "New note",
                "body": "  Saved body\n\n ",
                "owner": self.other_owner.pk,
                "version": 88,
                "id": "00000000-0000-0000-0000-000000000001",
            },
        )

        note = Note.objects.get(title="New note")
        self.assertRedirects(response, reverse("note_detail", args=[note.pk]))
        self.assertEqual(note.owner, self.owner)
        self.assertEqual(note.body, "  Saved body\n\n ")
        self.assertEqual(note.version, 1)
        self.assertEqual(set(NoteForm.base_fields), {"title", "body"})

    def test_detail_displays_note_content(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(
            owner=self.owner,
            title="Detail title",
            body="First line\nSecond line",
        )

        response = self.client.get(reverse("note_detail", args=[note.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, note.title)
        self.assertContains(response, "First line")
        self.assertContains(response, "Second line")

    def test_update_changes_only_title_and_body(self):
        from datetime import timedelta
        from unittest.mock import patch

        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Before", body="Old")
        original_updated_at = note.updated_at
        edit_url = reverse("note_edit", args=[note.pk])
        edit_page = self.client.get(edit_url)
        expected_version = edit_page.context["form"]["expected_version"].value()
        self.assertContains(edit_page, 'name="expected_version"')
        self.assertContains(edit_page, 'type="hidden"')
        self.assertNotContains(edit_page, 'name="version"')
        updated_at = original_updated_at + timedelta(seconds=1)

        with patch("notes.views.timezone.now", return_value=updated_at):
            response = self.client.post(
                edit_url,
                {
                    "title": "After",
                    "body": "Updated body",
                    "expected_version": expected_version,
                    "owner": self.other_owner.pk,
                    "version": 700,
                },
            )

        note.refresh_from_db()
        self.assertRedirects(response, reverse("note_detail", args=[note.pk]))
        self.assertEqual(note.title, "After")
        self.assertEqual(note.body, "Updated body")
        self.assertEqual(note.owner, self.owner)
        self.assertEqual(note.version, 2)
        self.assertGreater(note.updated_at, original_updated_at)

    def test_stale_edit_returns_conflict_preserves_draft_and_keeps_database_content(
        self,
    ):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Original", body="Base")
        edit_url = reverse("note_edit", args=[note.pk])
        first = self.client.post(
            edit_url,
            {"title": "Latest title", "body": "Latest body", "expected_version": 1},
        )
        self.assertRedirects(first, reverse("note_detail", args=[note.pk]))

        stale = self.client.post(
            edit_url,
            {
                "title": "Stale draft title",
                "body": "Stale draft body",
                "expected_version": 1,
            },
        )

        note.refresh_from_db()
        self.assertEqual(stale.status_code, 409)
        self.assertContains(
            stale, "This note changed after you opened it", status_code=409
        )
        self.assertContains(stale, "Stale draft title", status_code=409)
        self.assertContains(stale, "Stale draft body", status_code=409)
        self.assertEqual(stale.context["form"]["expected_version"].value(), "1")
        self.assertEqual(note.title, "Latest title")
        self.assertEqual(note.body, "Latest body")
        self.assertEqual(note.version, 2)

    def test_two_clients_with_the_same_initial_version_only_first_update_succeeds(self):
        from django.test import Client
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Initial", body="Body")
        client_a = Client()
        client_b = Client()
        client_a.force_login(self.owner)
        client_b.force_login(self.owner)
        edit_url = reverse("note_edit", args=[note.pk])
        form_a = client_a.get(edit_url).context["form"]
        form_b = client_b.get(edit_url).context["form"]
        version_a = form_a["expected_version"].value()
        version_b = form_b["expected_version"].value()
        self.assertEqual(version_a, version_b)

        first = client_a.post(
            edit_url,
            {"title": "First save", "body": "A", "expected_version": version_a},
        )
        second = client_b.post(
            edit_url,
            {"title": "Second save", "body": "B", "expected_version": version_b},
        )

        note.refresh_from_db()
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(note.title, "First save")
        self.assertEqual(note.body, "A")
        self.assertEqual(note.version, 2)

    def test_missing_or_invalid_edit_versions_do_not_modify_the_note(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Original", body="Body")
        edit_url = reverse("note_edit", args=[note.pk])
        invalid_tokens = (
            ("missing", None),
            ("malformed", "not-an-integer"),
            ("zero", "0"),
            ("negative", "-1"),
        )

        for label, token in invalid_tokens:
            with self.subTest(version=label):
                data = {"title": "Attempted update", "body": "Changed"}
                if token is not None:
                    data["expected_version"] = token
                response = self.client.post(edit_url, data)
                note.refresh_from_db()
                self.assertEqual(response.status_code, 400)
                self.assertIn("expected_version", response.context["form"].errors)
                self.assertEqual(note.title, "Original")
                self.assertEqual(note.body, "Body")
                self.assertEqual(note.version, 1)

    def test_note_deleted_after_edit_page_load_returns_not_found_on_submit(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Will be deleted")
        edit_url = reverse("note_edit", args=[note.pk])
        expected_version = (
            self.client.get(edit_url).context["form"]["expected_version"].value()
        )
        Note.objects.filter(pk=note.pk, owner=self.owner).delete()

        response = self.client.post(
            edit_url,
            {
                "title": "Draft",
                "body": "Draft body",
                "expected_version": expected_version,
            },
        )

        self.assertEqual(response.status_code, 404)

    def test_validation_failures_show_errors_and_preserve_submitted_values(self):
        from django.urls import reverse

        from notes.models import Note

        response = self.client.post(
            reverse("note_create"),
            {"title": "   ", "body": "Keep this draft"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required.")
        self.assertContains(response, "Keep this draft")
        self.assertEqual(response.context["form"]["title"].value(), "   ")

        response = self.client.post(
            reverse("note_create"),
            {"title": "Valid title", "body": "x" * 100_001},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ensure this value has at most 100000 characters")
        self.assertEqual(len(response.context["form"]["body"].value()), 100_001)

        note = Note.objects.create(owner=self.owner, title="Original title")
        response = self.client.post(
            reverse("note_edit", args=[note.pk]),
            {
                "title": "\t",
                "body": "Keep this update draft",
                "expected_version": 1,
            },
        )
        note.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Keep this update draft")
        self.assertEqual(
            response.context["form"]["body"].value(), "Keep this update draft"
        )
        self.assertEqual(note.title, "Original title")

    def test_delete_requires_confirmation_then_post_deletes(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Delete me")
        delete_url = reverse("note_delete", args=[note.pk])

        confirmation = self.client.get(delete_url)
        self.assertEqual(confirmation.status_code, 200)
        self.assertTrue(Note.objects.filter(pk=note.pk).exists())
        expected_version = confirmation.context["form"]["expected_version"].value()
        self.assertContains(confirmation, 'name="expected_version"')
        self.assertContains(confirmation, 'type="hidden"')

        response = self.client.post(
            delete_url,
            {"expected_version": expected_version},
        )

        self.assertRedirects(response, reverse("note_list"))
        self.assertFalse(Note.objects.filter(pk=note.pk).exists())

    def test_stale_delete_returns_conflict_and_preserves_the_newer_note(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Original", body="Old")
        delete_url = reverse("note_delete", args=[note.pk])
        confirmation = self.client.get(delete_url)
        expected_version = confirmation.context["form"]["expected_version"].value()

        update = self.client.post(
            reverse("note_edit", args=[note.pk]),
            {"title": "Newer title", "body": "Newer body", "expected_version": 1},
        )
        self.assertEqual(update.status_code, 302)

        response = self.client.post(
            delete_url,
            {"expected_version": expected_version},
        )

        note.refresh_from_db()
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "Nothing was deleted", status_code=409)
        self.assertContains(response, "Reload latest confirmation", status_code=409)
        self.assertEqual(response.context["form"]["expected_version"].value(), "1")
        self.assertEqual(note.title, "Newer title")
        self.assertEqual(note.body, "Newer body")
        self.assertEqual(note.version, 2)

    def test_missing_or_invalid_delete_versions_do_not_delete_notes(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Keep this note")
        delete_url = reverse("note_delete", args=[note.pk])
        invalid_tokens = (
            ("missing", None),
            ("malformed", "not-an-integer"),
            ("zero", "0"),
            ("negative", "-1"),
        )

        for label, token in invalid_tokens:
            with self.subTest(version=label):
                data = {} if token is None else {"expected_version": token}
                response = self.client.post(delete_url, data)
                self.assertEqual(response.status_code, 400)
                self.assertIn("expected_version", response.context["form"].errors)
                self.assertTrue(Note.objects.filter(pk=note.pk).exists())

    def test_note_deleted_after_confirmation_load_returns_not_found(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Will be deleted")
        delete_url = reverse("note_delete", args=[note.pk])
        expected_version = (
            self.client.get(delete_url).context["form"]["expected_version"].value()
        )
        Note.objects.filter(pk=note.pk, owner=self.owner).delete()

        response = self.client.post(
            delete_url,
            {"expected_version": expected_version},
        )

        self.assertEqual(response.status_code, 404)

    def test_anonymous_users_are_redirected_from_every_notes_endpoint(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Protected")
        self.client.logout()
        requests = (
            ("get", reverse("note_list")),
            ("get", reverse("note_create")),
            ("post", reverse("note_create")),
            ("get", reverse("note_detail", args=[note.pk])),
            ("get", reverse("note_edit", args=[note.pk])),
            ("post", reverse("note_edit", args=[note.pk])),
            ("get", reverse("note_delete", args=[note.pk])),
            ("post", reverse("note_delete", args=[note.pk])),
        )

        for method, url in requests:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url)
                self.assertRedirects(
                    response,
                    f"{reverse('login')}?next={url}",
                    fetch_redirect_response=False,
                )

    def test_foreign_note_uuid_is_not_found_for_detail_edit_or_delete(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.other_owner, title="Other owner's note")
        urls = (
            reverse("note_detail", args=[note.pk]),
            reverse("note_edit", args=[note.pk]),
            reverse("note_delete", args=[note.pk]),
        )

        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.post(reverse("note_edit", args=[note.pk]), {}).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(reverse("note_delete", args=[note.pk]), {}).status_code,
            404,
        )

    def test_csrf_rejects_create_update_and_delete_posts_without_a_token(self):
        from django.test import Client
        from django.urls import reverse

        from notes.models import Note

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        note = Note.objects.create(owner=self.owner, title="Protected note")

        requests = (
            (reverse("note_create"), {"title": "New", "body": ""}),
            (reverse("note_edit", args=[note.pk]), {"title": "Changed", "body": ""}),
            (reverse("note_delete", args=[note.pk]), {}),
        )
        for url, data in requests:
            with self.subTest(url=url):
                self.assertEqual(csrf_client.post(url, data).status_code, 403)
        self.assertTrue(Note.objects.filter(pk=note.pk).exists())

    def test_all_note_pages_use_private_no_store_cache_headers(self):
        from django.urls import reverse

        from notes.models import Note

        note = Note.objects.create(owner=self.owner, title="Private")
        urls = (
            reverse("note_list"),
            reverse("note_create"),
            reverse("note_detail", args=[note.pk]),
            reverse("note_edit", args=[note.pk]),
            reverse("note_delete", args=[note.pk]),
        )
        expected = "max-age=0, no-cache, no-store, must-revalidate, private"

        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Cache-Control"], expected)


class NoteConcurrentUpdateTests(TransactionTestCase):
    def test_concurrent_updates_from_separate_connections_have_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from unittest.mock import patch

        from django.contrib.auth import get_user_model
        from django.db import connections
        from django.db.models.query import QuerySet
        from django.test import Client
        from django.urls import reverse

        from notes.models import Note

        owner = get_user_model().objects.create_user(username="concurrent-owner")
        note = Note.objects.create(owner=owner, title="Initial", body="Base")
        edit_url = reverse("note_edit", args=[note.pk])
        clients = (Client(), Client())
        for client in clients:
            client.force_login(owner)

        update_barrier = Barrier(2)
        original_update = QuerySet.update

        def wait_for_both_note_updates(queryset, *args, **kwargs):
            if queryset.model is Note and "version" in kwargs:
                update_barrier.wait(timeout=10)
            return original_update(queryset, *args, **kwargs)

        submissions = (
            {"title": "Save A", "body": "Body A", "expected_version": 1},
            {"title": "Save B", "body": "Body B", "expected_version": 1},
        )

        def post_from_separate_connection(client, data):
            try:
                return client.post(edit_url, data)
            finally:
                connections.close_all()

        with (
            patch.object(QuerySet, "update", wait_for_both_note_updates),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            responses = list(
                executor.map(
                    lambda pair: post_from_separate_connection(*pair),
                    zip(clients, submissions, strict=True),
                )
            )

        note.refresh_from_db()
        self.assertCountEqual(
            [response.status_code for response in responses], [302, 409]
        )
        self.assertEqual(note.version, 2)
        self.assertIn(note.title, {"Save A", "Save B"})
        expected_body = "Body A" if note.title == "Save A" else "Body B"
        self.assertEqual(note.body, expected_body)
