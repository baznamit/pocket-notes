# pocket-notes

A minimal Django foundation for a personal online notepad. This repository
contains the project skeleton and local development/CI setup only; note
management, registration, and production provisioning are intentionally not
implemented.

## Requirements

- Python 3.12
- PostgreSQL 14 or newer

The application uses Django templates and plain CSS, without a frontend
framework. PostgreSQL is used both locally and in production; SQLite is not a
supported fallback.

## Local setup

Install PostgreSQL with your operating system's package manager, then create a
local database and user. For example, from `psql` as a PostgreSQL administrator:

```sql
CREATE USER pocket_notes WITH PASSWORD 'choose-a-local-password';
CREATE DATABASE pocket_notes OWNER pocket_notes;
```

Create and activate a virtual environment, then install the pinned dependencies:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

Copy `.env.example` to `.env` and export its values in your shell (or set the
same variables using your preferred local environment manager). Django does
not load `.env` files automatically.

```sh
export SECRET_KEY='a-long-random-local-only-secret'
export DEBUG=true
export ALLOWED_HOSTS=localhost,127.0.0.1,testserver
export CSRF_TRUSTED_ORIGINS=
export DATABASE_URL='postgresql://pocket_notes@localhost:5432/pocket_notes'
export PGPASSWORD='the-local-password-you-set'
```

Environment parsing:

- `DEBUG` accepts `true` or `false`, case-insensitively; any other value is an
  error. It defaults to `false`.
- `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` are comma-separated values. Empty
  entries and surrounding whitespace are ignored. Origins must include their
  scheme, for example `https://notes.example.com`.
- `DATABASE_URL` is parsed by `dj-database-url`. It is mandatory in every
  environment. In production (`DEBUG=false`) it must specify
  `sslmode=verify-full`, which encrypts the connection and verifies the
  PostgreSQL server certificate and hostname.
- `SECRET_KEY` is mandatory. Production also requires non-empty host and
  trusted-origin lists. Missing or invalid settings cause a clear startup
  error; the application never silently switches to SQLite.

Run database migrations and start the development server:

```sh
python manage.py migrate
python manage.py runserver
```

Visit <http://127.0.0.1:8000/> for the placeholder landing page and
<http://127.0.0.1:8000/health/> for the process health check. The health check
returns only `ok` and does not query or write to the database.

## Checks and static files

Run the same core checks used by CI:

```sh
ruff check .
ruff format --check .
python manage.py check
python manage.py test
python manage.py collectstatic --noinput
```

`scripts/build.sh` is the static-file build step for hosting platforms such as
Render. It collects static files only; database migrations are deliberately
not run during server-worker startup. Start a web process with:

```sh
scripts/start.sh
```

## Deployment boundary

Production is intended to use a manually provisioned Supabase PostgreSQL
project and Render hosting. Provision those resources separately; this
repository does not create or configure cloud resources. Set the required
environment variables in the hosting provider, use a `DATABASE_URL` with
`sslmode=verify-full`, and configure `ALLOWED_HOSTS` and
`CSRF_TRUSTED_ORIGINS` for the deployed domain. Never put real credentials in
`.env.example` or commit a local `.env`.

The pinned dependencies are limited to Django (LTS framework), Psycopg 3
(PostgreSQL driver), `dj-database-url` (DATABASE_URL parsing), Gunicorn (WSGI
server), WhiteNoise (static-file serving), and Ruff (linting/formatting).
GitHub Actions uses only its disposable PostgreSQL service and never receives
production configuration.

No `CONTEXT.md` or `IMPLEMENTATION_PLAN.md` was present when this foundation
was created. Add those files if a project-specific work packet should guide
subsequent implementation. Later product work should follow the requirements
in the originating issue; no Note model or production tables are created here.
