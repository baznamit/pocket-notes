# Backup and restore

The JSON download from `/notes/export/` is a portable copy of note content. It
does not include database schema, users, or migration state. The encrypted
PostgreSQL archive described here is the recovery copy for the Django-owned
`pocket_notes` schema.

## Status and gates

The backup implementation and workflow are present, but neither a controlled
database connection test nor a restore drill has been performed. This is not
evidence that a backup or restore succeeds. The workflow remains gated off:
the job runs only from the default branch when `BACKUP_ENABLED` is exactly
`true`. Leave that variable unset until the controlled connection test and
restore drill below both pass. Production enablement is a separate manual
decision after those validations.

## Backup workflow

`.github/workflows/backup.yml` supports a daily scheduled run at 03:23 UTC and
manual `workflow_dispatch`. GitHub schedules run from the default branch. The
job has a 20-minute limit, serializes backup runs, and uploads only the
timestamped encrypted `.pgdump.age` artifact for 30 days.

The workflow runs only from the default branch and only when the repository
variable `BACKUP_ENABLED` is exactly `true`. This repository change does not
enable the workflow or create any GitHub secrets or variables.

After validation, configure these values in the private repository:

| Name | GitHub setting | Value |
| --- | --- | --- |
| `BACKUP_DATABASE_URL` | Actions secret | Exact Supabase Session Pooler URL for the dedicated `pocket_notes_backup` role, using port 5432 and the dashboard-provided host. |
| `AGE_RECIPIENT` | Actions variable | The public `age1...` recipient. The private age identity must remain offline and must not be stored in GitHub. |
| `SUPABASE_CA_CERT_BASE64` | Actions variable | Base64 encoding of the current Supabase root CA certificate. This is public certificate material, not a credential. |
| `BACKUP_ENABLED` | Actions variable | Set to `true` only after the checks above and restore drill pass. |

The workflow pins `actions/checkout` v4.2.2 to commit
[`11bd71901bbe5b1630ceea73d27597364c9af683`](https://github.com/actions/checkout/releases/tag/v4.2.2),
`actions/upload-artifact` v4.6.2 to commit
[`ea165f8d65b6e75b540449e92b4886f43607fa02`](https://github.com/actions/upload-artifact/releases/tag/v4.6.2),
and the official PostgreSQL 17 image to Docker Hub index digest
[`sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7`](https://hub.docker.com/layers/library/postgres/17-bookworm/images/sha256-1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7).
It installs age v1.4.0 from the upstream Linux amd64 release archive and
checks SHA-256
`63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd`
before installing either binary. The release and checksum are published by
[the age v1.4.0 release](https://github.com/FiloSottile/age/releases/tag/v1.4.0).
It uses the `ubuntu-24.04` hosted-runner label. These values were checked on
2026-12-13. Review and update pins deliberately. Python and CA certificates
are still installed from the pinned image's Debian repositories during the
job; those package revisions are not snapshot-pinned.

age v1.4.0 generates post-quantum identities by default. Generate the backup
identity and public recipient with age v1.4.0 or later, keep the private
identity offline, and configure only the public recipient in GitHub. Use a
compatible age version for the restore drill. Do not reuse a legacy X25519
recipient; age v1.4.0 warns when one is used.

Do not put runtime or migrator URLs in `BACKUP_DATABASE_URL`. The script
validates the configured role name, pooler host suffix, and port before it
starts any external command. Its child processes receive connection fields
through libpq environment variables and the password through a mode-0600
temporary `.pgpass` file. Every child process receives only `PATH` and
`TMPDIR`, with the required PostgreSQL variables added only for the database
client. Database URLs, ambient environment credentials and `PGPASSWORD` are
not passed to child processes or printed.

The script requires PostgreSQL 17 `pg_dump` and `pg_restore`, age, a readable
CA file, and the variables above. It uses `sslmode=verify-full`, dumps only
`pocket_notes` in custom format with source ownership and ACLs omitted, checks
the archive with `pg_restore --list`, then encrypts it. Plaintext archive and
password files live in a private temporary directory and are removed on both
success and failure. Only encrypted files are placed in the artifact directory.
The local default output directory is `backups/`, which is ignored by Git; do
not direct output into static or media directories.

PostgreSQL custom archives retain ownership entries in their archive catalog;
`pg_dump --no-owner` alone does not remove them. The restore command must also
use `pg_restore --no-owner` so destination objects are owned by the restore
role. ACLs are excluded from the dump with `--no-privileges`.

GitHub schedule runs can be delayed or skipped, and artifacts expire. Check the
latest successful run regularly; a missed daily run means the 24-hour recovery
target is not met. Keep a downloaded encrypted copy offline at least monthly.
Before relying on 30-day retention, check the repository owner's artifact
storage allowance and current usage. Retention is capped by repository or
organization policy.

## Controlled connection test

This is a manual precondition to enabling the workflow. Run it from a trusted,
disposable workstation or isolated environment using the exact Session Pooler
host, port 5432, `postgres` database, CA certificate, and dedicated backup
role. Do not use the runtime or migrator role. Do not place a password in a
command argument, shell history, or logs. Keep shell tracing disabled. Store
the credential only in a mode-0600 `PGPASSFILE`, with colons and backslashes
escaped as required by libpq. Set `PGSSLMODE=verify-full` and
`PGSSLROOTCERT` to the current Supabase CA file before invoking `psql` or
`pg_dump`.

Configure the connection without putting a password or URL in the command
line. Use the exact role name from `config/database_roles.py` and the host
provided by the Supabase dashboard:

```sh
export PGHOST='<exact-session-pooler-host>'
export PGPORT=5432
export PGDATABASE=postgres
export PGUSER='<dedicated-backup-role-from-config/database_roles.py>'
export PGPASSFILE='<private-mode-0600-pgpass-file>'
export PGSSLMODE=verify-full
export PGSSLROOTCERT='<path-to-current-supabase-ca-certificate>'
export PGCONNECT_TIMEOUT=10
psql --no-password -X -v ON_ERROR_STOP=1
```

Do not enable shell tracing while these variables are set. The password value
exists only in the protected passfile; the URL is not required for these
manual checks.

First connect with `psql --no-password -X -v ON_ERROR_STOP=1` and run the
following checks. The output must show the expected role/database and an SSL
connection. All privileged role attributes and database CREATE must be false;
the role must have no memberships; `pocket_notes` must have USAGE but not
CREATE; unrelated application schemas must have neither USAGE nor CREATE.

```sql
SELECT current_user, current_database(),
       r.rolsuper, r.rolcreaterole, r.rolcreatedb, r.rolreplication,
       r.rolbypassrls,
       has_database_privilege(current_user, current_database(), 'CREATE')
         AS can_create_schema
FROM pg_roles AS r
WHERE r.rolname = current_user;

SELECT ssl, version, cipher
FROM pg_stat_ssl
WHERE pid = pg_backend_pid();

SELECT rolname AS inherited_role
FROM pg_roles
WHERE rolname <> current_user
  AND pg_has_role(current_user, oid, 'MEMBER');

SELECT nspname,
       has_schema_privilege(current_user, oid, 'USAGE') AS can_use,
       has_schema_privilege(current_user, oid, 'CREATE') AS can_create
FROM pg_namespace
WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'
ORDER BY nspname;
```

Also check whether target tables use row-level security. PostgreSQL 17
`pg_dump` disables row filtering by default and needs privileges to bypass RLS;
`--enable-row-security` would dump only rows visible to the backup role and is
not suitable for a complete recovery archive. If any target table has RLS,
stop and explicitly review how a complete dump can be made without granting
unnecessary broad access. See the PostgreSQL 17
[`pg_dump` RLS behavior](https://www.postgresql.org/docs/17/app-pgdump.html).

```sql
SELECT n.nspname AS schema_name, c.relname AS table_name,
       c.relrowsecurity, c.relforcerowsecurity
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = 'pocket_notes'
  AND c.relkind IN ('r', 'p')
ORDER BY c.relname;
```

Next inspect effective table privileges. Every relation required by the
application's dump in `pocket_notes` must be readable; all write privileges
must be false. Rows in unrelated application schemas must not be accessible.

```sql
SELECT n.nspname AS schema_name, c.relname AS object_name, c.relkind,
       has_table_privilege(current_user, c.oid, 'SELECT') AS can_select,
       has_table_privilege(current_user, c.oid, 'INSERT') AS can_insert,
       has_table_privilege(current_user, c.oid, 'UPDATE') AS can_update,
       has_table_privilege(current_user, c.oid, 'DELETE') AS can_delete,
       has_table_privilege(current_user, c.oid, 'TRUNCATE') AS can_truncate
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
ORDER BY n.nspname, c.relname;

SELECT n.nspname AS schema_name, c.relname AS sequence_name,
       has_sequence_privilege(current_user, c.oid, 'SELECT') AS can_select,
       has_sequence_privilege(current_user, c.oid, 'USAGE') AS can_use,
       has_sequence_privilege(current_user, c.oid, 'UPDATE') AS can_update
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind = 'S'
  AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
ORDER BY n.nspname, c.relname;
```

For sequences in `pocket_notes`, SELECT must be true and USAGE/UPDATE false;
all three must be false in unrelated application schemas. Check default ACLs
as well so future tables/sequences do not silently become unreadable or
writable by the backup role. This query reports explicit defaults granting
privileges to the backup role or PUBLIC; investigate every result and the
default function EXECUTE policy before proceeding.

```sql
SELECT COALESCE(n.nspname, '<all schemas>') AS schema_name,
       owner.rolname AS object_owner,
       d.defaclobjtype,
       CASE WHEN acl.grantee = 0 THEN 'PUBLIC' ELSE grantee.rolname END AS grantee,
       acl.privilege_type, acl.is_grantable
FROM pg_default_acl AS d
JOIN pg_roles AS owner ON owner.oid = d.defaclrole
LEFT JOIN pg_namespace AS n ON n.oid = d.defaclnamespace
CROSS JOIN LATERAL aclexplode(d.defaclacl) AS acl
LEFT JOIN pg_roles AS grantee ON grantee.oid = acl.grantee
WHERE acl.grantee = 0
   OR acl.grantee = (SELECT oid FROM pg_roles WHERE rolname = current_user)
ORDER BY schema_name, object_owner, d.defaclobjtype, grantee;
```

`pg_default_acl` records customized defaults; when no row exists PostgreSQL
uses its built-in defaults. Run the query for each role that creates objects
in `pocket_notes`. Ensure future tables and sequences become readable by the
backup role, with no future write grants. PostgreSQL 17 documents these
catalog semantics in [`pg_default_acl`](https://www.postgresql.org/docs/17/catalog-pg-default-acl.html)
and [`ALTER DEFAULT PRIVILEGES`](https://www.postgresql.org/docs/17/sql-alterdefaultprivileges.html).

Superuser, role creation, database creation, and replication attributes must
be false. `rolbypassrls` should normally be false too; if row-level security
exists in the dump scope, do not enable it automatically to make the dump pass.
The role must have no memberships in owner, runtime, migrator, superuser, or
broad read/write roles. Check direct grants as well as inherited and PUBLIC
grants; the `has_*_privilege` results above include effective privileges. If
any required table/sequence cannot be read, any write privilege exists, or an
unrelated schema is accessible, stop and correct role grants before testing a
dump. The role name alone is not proof of read-only permissions.

Only after these checks pass, run the script's schema-scoped `pg_dump` and
`pg_restore --list` validation with the same role, verified TLS settings and
CA. Keep the plaintext archive in a private temporary directory and delete it
after inspection. Confirm the archive lists the expected `pocket_notes`
objects and no unrelated schema. This is the controlled connection test; it
does not validate restoration.

## Restore drill

The restore drill is a separate validation stage and must succeed before
setting `BACKUP_ENABLED=true`. Use a successful encrypted artifact from the
controlled connection test or a subsequent gated run, then follow the steps
below against an empty disposable PostgreSQL 17 database. Record that notes,
users, constraints, indexes, and migration state were validated. Only after
that drill should an authorized repository administrator consider enabling
scheduled production backups. This implementation does not enable the gate.

Restore is a manual operation. There is no automated production restore job.
Keep the private age identity separate from the backup artifact and recoverable
offline. Never put it in the repository, CI, or the web service environment.

1. Download a successful encrypted artifact and decrypt it on a trusted local
   machine with the offline age v1.4.0-compatible identity.
2. Create a new, empty disposable PostgreSQL 17 database from `template0`. Do
   not point restore tools at a production or unrelated Supabase database.
3. Recreate local owner, runtime, and backup roles/grants according to the
   database role setup. Restore as the local owner/migrator role, never as the
   runtime or read-only backup role.
4. Run the restore against that empty database. For example:

   ```sh
   pg_restore --exit-on-error --single-transaction --no-owner \
     --no-privileges --dbname=pocket_notes_restore_local decrypted.pgdump
   ```

   Do not add `--clean` or `--create`.
5. Check the restored note and user counts, foreign keys, title/body/version
   constraints, owner/update index, and `django_migrations` records. Run the
   app against this local database, verify a login and note read, then apply
   later migrations only to this disposable restore if needed.
6. Remove the decrypted archive and disposable database after recording the
   drill result. Keep the encrypted source artifact and age identity separate.

The database archive includes Django user password hashes and session data in
addition to notes. Treat it as sensitive personal data. Before any approved
production recovery, invalidate restored sessions, review account credentials,
and recreate target roles/grants and passwords. Require explicit human approval
for a production restore; prefer restoring to a new target and doing a reviewed
cutover instead of overwriting the live database.

The schema-scoped dump does not include Supabase-managed schemas, global roles,
or objects outside `pocket_notes`. Confirm the schema has no external object
dependencies in the restore drill. PostgreSQL `pg_dump` gives a consistent
snapshot while writes continue, but a daily backup can still lose saved edits
since the last successful run.
