import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import keepalive


class KeepaliveTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name)
        self.ca_certificate = self.root / "supabase-ca.crt"
        self.ca_certificate.write_text("test CA", encoding="utf-8")
        self.password = "secret:with\\\\characters"
        self.environ = {
            "KEEPALIVE_DATABASE_URL": (
                "postgresql://pocket_notes_keepalive.mvrpcuralzvuqtkjglfp:"
                "secret%3Awith%5C%5Ccharacters@"
                "aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
            ),
            "DATABASE_SSLROOTCERT": str(self.ca_certificate),
            "KEEPALIVE_DATABASE_USERNAME": keepalive.EXPECTED_DATABASE_USERNAME,
            "KEEPALIVE_DATABASE_HOST": keepalive.EXPECTED_DATABASE_HOST,
            "KEEPALIVE_DATABASE_PORT": str(keepalive.EXPECTED_DATABASE_PORT),
            "KEEPALIVE_DATABASE_NAME": keepalive.EXPECTED_DATABASE_NAME,
            "PATH": "/usr/bin",
            "TMPDIR": str(self.root),
        }

    def test_successful_connection_and_exact_query(self):
        with patch.object(
            keepalive.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "1\n"),
        ) as run:
            keepalive.run_keepalive(environ=self.environ)

        args = run.call_args.args[0]
        self.assertEqual(args[-2:], ["-c", "SELECT 1;"])
        self.assertEqual(args[0], "psql")

    def test_child_process_has_tls_timeout_and_no_ambient_environment(self):
        environ = {
            **self.environ,
            "AWS_SECRET_ACCESS_KEY": "ambient-secret",
            "PGPASSWORD": "ambient-password",
            "PGGSSENCMODE": "prefer",
            "PGSSLMODE": "disable",
            "PGSSLROOTCERT": "/wrong/ca.crt",
            "PGHOST": "attacker.invalid",
            "DATABASE_URL": "postgresql://runtime:secret@localhost/db",
            "KEEPALIVE_DATABASE_URL": self.environ["KEEPALIVE_DATABASE_URL"],
        }
        with patch.object(
            keepalive.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "1\n"),
        ) as run:
            keepalive.run_keepalive(environ=environ)

        child_environment = run.call_args.kwargs["env"]
        self.assertEqual(child_environment["PGSSLMODE"], "verify-full")
        self.assertEqual(child_environment["PGGSSENCMODE"], "disable")
        self.assertEqual(child_environment["PGSSLROOTCERT"], str(self.ca_certificate))
        self.assertEqual(child_environment["PGHOST"], keepalive.EXPECTED_DATABASE_HOST)
        self.assertEqual(child_environment["PGCONNECT_TIMEOUT"], "5")
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", child_environment)
        self.assertNotIn("PGPASSWORD", child_environment)
        self.assertNotIn("DATABASE_URL", child_environment)
        self.assertNotIn("KEEPALIVE_DATABASE_URL", child_environment)

    def test_inherited_connection_settings_cannot_override_required_values(self):
        environ = {
            **self.environ,
            "PGGSSENCMODE": "prefer",
            "PGSSLMODE": "disable",
            "PGSSLROOTCERT": "/wrong/ca.crt",
            "PGHOST": "attacker.invalid",
            "PGPORT": "6543",
            "PGDATABASE": "other",
            "PGUSER": "attacker",
        }
        with patch.object(
            keepalive.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "1\n"),
        ) as run:
            keepalive.run_keepalive(environ=environ)

        child_environment = run.call_args.kwargs["env"]
        self.assertEqual(child_environment["PGGSSENCMODE"], "disable")
        self.assertEqual(child_environment["PGSSLMODE"], "verify-full")
        self.assertEqual(child_environment["PGSSLROOTCERT"], str(self.ca_certificate))
        self.assertEqual(child_environment["PGHOST"], keepalive.EXPECTED_DATABASE_HOST)
        self.assertEqual(child_environment["PGPORT"], "5432")
        self.assertEqual(child_environment["PGDATABASE"], "postgres")
        self.assertEqual(
            child_environment["PGUSER"], keepalive.EXPECTED_DATABASE_USERNAME
        )

    def test_missing_endpoint_configuration_is_rejected(self):
        environ = {**self.environ}
        del environ["KEEPALIVE_DATABASE_HOST"]
        with self.assertRaisesRegex(
            keepalive.KeepaliveError, "configuration is incomplete"
        ):
            keepalive.run_keepalive(environ=environ)

    def test_passfile_is_restricted_and_cleaned_up(self):
        observed = {}

        def run(*args, **kwargs):
            passfile = Path(kwargs["env"]["PGPASSFILE"])
            observed["path"] = passfile
            observed["mode"] = passfile.stat().st_mode & 0o777
            observed["contents"] = passfile.read_text(encoding="utf-8")
            return subprocess.CompletedProcess([], 0, "1\n")

        with patch.object(keepalive.subprocess, "run", side_effect=run):
            keepalive.run_keepalive(environ=self.environ)

        self.assertEqual(observed["mode"], 0o600)
        self.assertIn(
            keepalive._pgpass_escape("secret:with\\\\characters"),
            observed["contents"],
        )
        self.assertFalse(observed["path"].exists())
        self.assertFalse(observed["path"].parent.exists())

    def test_incorrect_role_is_rejected(self):
        environ = {
            **self.environ,
            "KEEPALIVE_DATABASE_URL": self.environ["KEEPALIVE_DATABASE_URL"].replace(
                "pocket_notes_keepalive", "pocket_notes_runtime"
            ),
        }
        with self.assertRaisesRegex(keepalive.KeepaliveError, "dedicated keep-alive"):
            keepalive.run_keepalive(environ=environ)

    def test_incorrect_host_or_port_is_rejected(self):
        for old, new in (
            ("aws-0-ap-southeast-1.pooler.supabase.com", "other.pooler.supabase.com"),
            (":5432/", ":6543/"),
        ):
            with self.subTest(new=new):
                environ = {
                    **self.environ,
                    "KEEPALIVE_DATABASE_URL": self.environ[
                        "KEEPALIVE_DATABASE_URL"
                    ].replace(old, new),
                }
                with self.assertRaises(keepalive.KeepaliveError):
                    keepalive.run_keepalive(environ=environ)

    def test_missing_connection_url_is_rejected(self):
        environ = {
            key: value
            for key, value in self.environ.items()
            if key != "KEEPALIVE_DATABASE_URL"
        }
        with self.assertRaisesRegex(keepalive.KeepaliveError, "is required"):
            keepalive.run_keepalive(environ=environ)

    def test_query_parameters_and_fragments_are_rejected(self):
        for suffix in ("?sslmode=disable", "#fragment"):
            with self.subTest(suffix=suffix):
                environ = {
                    **self.environ,
                    "KEEPALIVE_DATABASE_URL": self.environ["KEEPALIVE_DATABASE_URL"]
                    + suffix,
                }
                with self.assertRaisesRegex(
                    keepalive.KeepaliveError, "query parameters"
                ):
                    keepalive.run_keepalive(environ=environ)

    def test_query_failure_is_reported_without_credentials(self):
        with patch.object(
            keepalive.subprocess,
            "run",
            side_effect=subprocess.CalledProcessError(1, "psql"),
        ):
            with self.assertRaisesRegex(
                keepalive.KeepaliveError, "connection or query"
            ) as error:
                keepalive.run_keepalive(environ=self.environ)
        self.assertNotIn(self.password, str(error.exception))

    def test_credential_redaction_from_cli_error(self):
        environ = {
            **self.environ,
            "KEEPALIVE_DATABASE_URL": self.environ["KEEPALIVE_DATABASE_URL"].replace(
                "secret%3Awith%5C%5Ccharacters", "distinct%3Asecret"
            ),
        }
        with patch.object(
            keepalive.subprocess,
            "run",
            side_effect=subprocess.CalledProcessError(1, "psql"),
        ):
            with patch("sys.stderr") as stderr:
                self.assertEqual(keepalive.main(environ=environ), 1)
                printed = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertNotIn("distinct:secret", printed)
        self.assertNotIn("distinct%3Asecret", printed)

    def test_unexpected_query_result_fails(self):
        with patch.object(
            keepalive.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "2\n"),
        ):
            with self.assertRaisesRegex(keepalive.KeepaliveError, "unexpected result"):
                keepalive.run_keepalive(environ=self.environ)


if __name__ == "__main__":
    unittest.main()
