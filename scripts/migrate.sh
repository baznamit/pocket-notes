#!/bin/sh
set -eu

if [ "$#" -eq 0 ]; then
    echo "Usage: scripts/migrate.sh {makemigrations|migrate|showmigrations|sqlmigrate} [args...]" >&2
    exit 2
fi

case "$1" in
    makemigrations|migrate|showmigrations|sqlmigrate) ;;
    *)
        echo "scripts/migrate.sh only runs migration-related Django commands." >&2
        exit 2
        ;;
esac

if [ -z "${MIGRATION_DATABASE_URL:-}" ]; then
    echo "MIGRATION_DATABASE_URL is required." >&2
    exit 1
fi

exec python -m scripts.migrate "$@"
