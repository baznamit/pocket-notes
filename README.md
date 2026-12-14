# Pocket Notes

A private Django notepad with authenticated note management and a portable JSON
export. Public registration and production provisioning are not implemented.

## Notes JSON export

An authenticated user can download only their own notes from
`GET /notes/export/`. The UTF-8 JSON attachment is named
`pocket-notes-YYYY-MM-DD.json` and uses this versioned structure:

```json
{
  "format": "pocket-notes-export",
  "format_version": 1,
  "exported_at": "2026-12-13T10:11:12Z",
  "notes": [
    {
      "id": "00000000-0000-0000-0000-000000000001",
      "title": "Example",
      "body": "First line\nSecond line",
      "created_at": "2026-12-12T09:30:00Z",
      "updated_at": "2026-12-13T10:00:00Z"
    }
  ]
}
```

Notes are ordered by most recently updated first, with UUID descending as a
stable tie-breaker. Timestamps are UTC ISO-8601 strings. The export includes
note IDs and content, but excludes owner IDs, internal versions, authentication
data, and database details. This is a content export, not a database backup;
import is not implemented.

## Requirements

- Python 3.12
- PostgreSQL 14 or newer (CI uses PostgreSQL 17)

The application uses Django templates and plain CSS. PostgreSQL is required in
local development and production; SQLite is not a supported fallback.

## Local development

Create a local database and its application schema. Run these statements as a
local PostgreSQL administrator:

```sql
CREATE USER pocket_notes WITH CREATEDB PASSWORD 'choose-a-local-password';
CREATE DATABASE pocket_notes OWNER pocket_notes;
\connect pocket_notes
CREATE SCHEMA pocket_notes AUTHORIZATION pocket_notes;
\connect postgres
CREATE DATABASE pocket_notes_test_template OWNER pocket_notes TEMPLATE template0;
\connect pocket_notes_test_template
CREATE SCHEMA pocket_notes AUTHORIZATION pocket_notes;
```

The template database is a disposable, empty PostgreSQL template containing
only the application schema. Django uses it to create an isolated test database
with `pocket_notes` present before test migrations run. The local development
role needs `CREATEDB` to let Django create and remove its test database.

Create a virtual environment, install pinned dependencies, and configure the
environment. Django does not load `.env` automatically; export the values or
use a local environment manager. `.env` is ignored by Git.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

For local PostgreSQL, set `DATABASE_URL` and `MIGRATION_DATABASE_URL` to the
local role, `DATABASE_SSLMODE=disable`, and `DATABASE_SEARCH_PATH=pocket_notes`.
URL-encode special characters in URL passwords. Keep the backup URL empty for
normal development. Run migrations through the restricted wrapper:

```sh
scripts/migrate.sh migrate --noinput
python manage.py runserver
```

Visit <http://127.0.0.1:8000/>. The `/health/` endpoint returns only `ok` and
does not query or write to the database.

## Database configuration

The Django application reads only `DATABASE_URL` for its default connection.
It must point to PostgreSQL and uses the low-privilege
`pocket_notes_runtime.mvrpcuralzvuqtkjglfp` role in production. Production
settings reject migration, backup, or other usernames. Local development and
CI may use their own PostgreSQL role while `DEBUG=true`. Django applies the
configured connection lifetime, timeout, TLS mode, optional CA path, and
`pocket_notes` search path to every default connection, including future auth
and session database operations.
`DATABASE_SEARCH_PATH` is restricted to the application schema to prevent
unsafe PostgreSQL options.

`DATABASE_SSLMODE` defaults to `verify-full`. Production (`DEBUG=false`)
requires that exact mode and a readable `DATABASE_SSLROOTCERT` CA certificate;
there is no TLS downgrade. Local PostgreSQL may use `disable` when it does not
provide TLS. Do not set production CA paths to placeholders.

The controlled migration wrapper accepts only `makemigrations`, `migrate`,
`showmigrations`, and `sqlmigrate`. It requires `MIGRATION_DATABASE_URL`, uses
it for the command, and does not print the URL. Production migrations require
the `pocket_notes_migrator.mvrpcuralzvuqtkjglfp` username; runtime and backup
roles are rejected. Supply this credential only to an authorized migration
environment, never the web service environment. The web process continues to
use `DATABASE_URL`.
This repository does not execute migrations against Supabase.

`BACKUP_DATABASE_URL` is used only by the separate encrypted backup workflow
and is never loaded by Django. The workflow requires the dedicated read-only
`pocket_notes_backup` role. See [backup and restore](docs/backup-and-restore.md)
for its enablement gate, required GitHub settings, and manual recovery drill.
The workflow remains disabled until its connection and restore procedure have
been validated.

### Supabase target

The separately provisioned target is project `pocket-notes`, reference
`mvrpcuralzvuqtkjglfp`, in `ap-southeast-1` (Singapore), PostgreSQL 17, with
application schema `pocket_notes`. Its intended roles are:

- `pocket_notes_runtime`: application reads and writes, without schema changes.
- `pocket_notes_migrator`: controlled schema migrations.
- `pocket_notes_backup`: read-only backup access.

Use the exact connection hostname, usernames, passwords, and CA certificate
from the Supabase dashboard. The pooler hostname and certificate are not
invented or included here. Put role passwords only in the relevant private
environment, never in source, test fixtures, logs, or CI. Passwords containing
special characters must be percent-encoded in PostgreSQL URLs. The Supabase
Data API configuration and authenticated role connectivity remain manual
follow-up steps. Before a future production release, an operator still needs
to disable and verify the Data API, retrieve the actual Session pooler hostname
and CA certificate, privately configure the three role passwords, test each
role's authenticated connection independently, and later apply and verify
Django migrations against this project. None of those actions are performed
by this repository task. This app uses direct PostgreSQL connections, not
Supabase Auth, SDKs, or API keys.

### Environment variables

See `.env.example` for the full template. Required settings are:

| Variable | Use |
| --- | --- |
| `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | Django configuration |
| `DATABASE_URL` | Runtime PostgreSQL connection only |
| `MIGRATION_DATABASE_URL` | Required only by `scripts/migrate.sh` |
| `BACKUP_DATABASE_URL` | Dedicated read-only backup connection for the separate encrypted backup workflow; not read by Django |
| `DATABASE_SSLMODE`, `DATABASE_SSLROOTCERT` | TLS mode and optional CA path; production requires verified TLS and a CA |
| `DATABASE_SEARCH_PATH` | Must be `pocket_notes` |
| `DATABASE_CONNECT_TIMEOUT` | Positive connection timeout in seconds |
| `DATABASE_CONN_MAX_AGE` | Non-negative Django connection lifetime in seconds |

Invalid booleans, URLs, PostgreSQL SSL modes, timeouts, lifetimes, schemas, or
production certificate configuration fail at startup with a message that does
not include credentials. The application does not silently select SQLite.

## CI and static files

GitHub Actions starts a disposable PostgreSQL 17 service, creates the
`pocket_notes` schema in the primary database, then creates a separate
schema-ready template database. Django clones that template for the test DB,
so migrations and tests run against an isolated database with the expected
search path. CI uses one disposable PostgreSQL service identity for runtime
and migration URLs. Non-production role flexibility is available only while
`DEBUG=true`; production (`DEBUG=false`) requires the exact runtime and
migration usernames. CI has no production Supabase secrets and never contacts
Supabase.

Run the same checks locally:

```sh
ruff check .
ruff format --check .
python manage.py check
python manage.py test
python manage.py collectstatic --noinput
```

`scripts/build.sh` collects static assets. `scripts/start.sh` starts Gunicorn;
database migrations are not run during web-worker startup.

## Hosting boundary

Production is intended to use a manually configured Supabase PostgreSQL
project and a separately configured hosting provider. This repository does
not provision cloud resources, configure hosting, create production tables,
or run production migrations. Runtime hosting receives only `DATABASE_URL`
and Django settings. Migration and backup credentials belong in separate,
controlled environments. Never add real credentials to `.env.example` or
commit `.env`.
