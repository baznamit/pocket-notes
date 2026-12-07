import os
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase
from django.urls import reverse

from config.env import read_bool, read_csv, read_database_url


class FoundationTests(TestCase):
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
        database_url = "postgresql://pocket_notes@localhost/pocket_notes"
        with patch.dict(os.environ, {"DATABASE_URL": database_url}):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "Production DATABASE_URL must include sslmode=verify-full.",
            ):
                read_database_url(debug=False)

        with patch.dict(
            os.environ,
            {"DATABASE_URL": f"{database_url}?sslmode=verify-full"},
        ):
            database = read_database_url(debug=False)

        self.assertEqual(database["OPTIONS"]["sslmode"], "verify-full")

    def test_database_url_is_required_instead_of_falling_back_to_sqlite(self):
        with patch.dict(os.environ):
            os.environ.pop("DATABASE_URL", None)
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "DATABASE_URL is required; SQLite is not a supported fallback.",
            ):
                read_database_url(debug=True)

    def test_database_url_must_use_postgresql(self):
        with patch.dict(os.environ, {"DATABASE_URL": "sqlite:///local.sqlite3"}):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "DATABASE_URL must use PostgreSQL; SQLite is not supported.",
            ):
                read_database_url(debug=True)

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
