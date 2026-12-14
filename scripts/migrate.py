#!/usr/bin/env python3
import os
import sys
from collections.abc import MutableMapping

from django.core.exceptions import ImproperlyConfigured

from config.database_roles import MIGRATION_DATABASE_USERNAME
from config.env import (
    read_bool,
    validate_database_role,
)

MIGRATION_COMMANDS = {"makemigrations", "migrate", "showmigrations", "sqlmigrate"}


def prepare_migration_environment(args, environ: MutableMapping[str, str]):
    if not args or args[0] not in MIGRATION_COMMANDS:
        raise ImproperlyConfigured(
            "Migration wrapper only accepts migration-related Django commands."
        )

    database_url = environ.get("MIGRATION_DATABASE_URL", "").strip()
    if not database_url:
        raise ImproperlyConfigured("MIGRATION_DATABASE_URL is required.")

    debug = read_bool("DEBUG", False, environ=environ)
    validate_database_role(
        database_url,
        debug=debug,
        expected_username=MIGRATION_DATABASE_USERNAME,
        setting_name="MIGRATION_DATABASE_URL",
    )

    environ["DATABASE_URL"] = database_url
    environ.pop("MIGRATION_DATABASE_URL", None)
    environ["DJANGO_SETTINGS_MODULE"] = "config.migration_settings"


def main():
    prepare_migration_environment(sys.argv[1:], os.environ)

    from django.core.management import execute_from_command_line

    execute_from_command_line(["manage.py", *sys.argv[1:]])


if __name__ == "__main__":
    try:
        main()
    except ImproperlyConfigured as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
