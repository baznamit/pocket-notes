# Supabase Free Plan keep-alive

This workflow makes one small PostgreSQL user query, `SELECT 1;`, on the
Supabase Session Pooler three times daily. It does not read or change Pocket
Notes data. Its purpose is to provide regular database activity for a Supabase
Free project.

The workflow is separate from database backups. It does not create a backup,
access application schemas, or use the backup or application database roles.

## Schedule and controls

`.github/workflows/keepalive.yml` runs at 02:15, 10:15, and 18:15 UTC
(07:45, 15:45, and 23:45 IST), and supports `workflow_dispatch`. The job runs
only when the selected ref is the repository's default branch. It does not
run on pull requests. It has `contents: read` permission, a concurrency guard,
a five-minute timeout, and no artifact upload.

The workflow-level concurrency group allows one active keep-alive run. With
`cancel-in-progress: false`, a new run does not cancel an active one. GitHub
keeps at most one pending run in a concurrency group; a newer pending run
replaces an older pending run. The schedule is eight hours apart and the job
is bounded to five minutes, so scheduled runs should not normally overlap.
The replacement behavior is acceptable for this best-effort activity signal;
it does mean a backlog of manual dispatches is not a durable queue.

## GitHub configuration

Configure these values in the repository's Actions settings. This change does
not create secrets or variables or enable production use.

| Name | GitHub setting | Value |
| --- | --- | --- |
| `KEEPALIVE_DATABASE_URL` | Actions secret | Complete PostgreSQL connection URL including the password. Treat the whole URL as a credential. URL-encode reserved password characters. Never reuse backup, runtime, or migrator credentials. |
| `KEEPALIVE_DATABASE_HOST` | Actions variable | `aws-0-ap-southeast-1.pooler.supabase.com` |
| `KEEPALIVE_DATABASE_PORT` | Actions variable | `5432` |
| `KEEPALIVE_DATABASE_NAME` | Actions variable | `postgres` |
| `KEEPALIVE_DATABASE_USERNAME` | Actions variable | `pocket_notes_keepalive.mvrpcuralzvuqtkjglfp` |
| `SUPABASE_CA_CERT_BASE64` | Actions variable | Base64 encoding of the current Supabase root CA certificate. Public certificate material, not a credential. |

The username, hostname, port, database, and project reference are ordinary
configuration values, not secrets. The script requires these Actions
variables to match this project's approved Session Pooler endpoint; missing
or mismatched configuration fails closed. It also parses the secret URL and
requires its username, hostname, port, and database to match those variables.
The URL must use PostgreSQL and cannot contain query parameters or fragments.

The URL is a credential because it contains the database password. Keep it
only in the `KEEPALIVE_DATABASE_URL` Actions secret or a trusted local secret
store. Do not put a real URL, password, private key, or other credential in
the repository, logs, command arguments, or `.env.example`.

The workflow decodes the public CA variable to a mode-0600 file. The script
uses that file with `sslmode=verify-full`, sets the validated hostname as
`PGHOST`, and disables GSSAPI encryption so libpq must perform TLS certificate
chain and hostname verification. The connection timeout is five seconds.
The password is written only to a temporary mode-0600 `.pgpass` file under a
mode-0700 directory removed on success or failure. Child processes receive
only `PATH`, `TMPDIR`, and explicitly constructed libpq settings; inherited
credentials and connection settings cannot override the required TLS or
endpoint values.

## Provision the dedicated role

Provision the role separately as a database administrator. The following SQL
creates the database role `pocket_notes_keepalive` with login and no elevated
role attributes, removes direct database grants, and grants direct CONNECT.
Set its password through a secure administrative channel; do not add a
plaintext password to this SQL or commit it. Supabase Session Pooler clients
use the project-qualified username shown above while PostgreSQL role
provisioning uses the base role name.

```sql
CREATE ROLE pocket_notes_keepalive
  LOGIN
  NOSUPERUSER
  NOCREATEDB
  NOCREATEROLE
  NOINHERIT
  NOREPLICATION
  NOBYPASSRLS;

REVOKE ALL PRIVILEGES ON DATABASE postgres FROM pocket_notes_keepalive;
GRANT CONNECT ON DATABASE postgres TO pocket_notes_keepalive;
```

The `REVOKE` above affects direct grants to this role only. It does not remove
permissions inherited from `PUBLIC`. PostgreSQL commonly grants `CONNECT` and
`TEMPORARY` on databases to `PUBLIC`, and `USAGE` on the `public` schema to
`PUBLIC`. PostgreSQL also commonly grants `EXECUTE` on functions to `PUBLIC`.
These effective privileges can exist even though no direct grants or role
memberships were added. Do not globally revoke privileges from `PUBLIC`
without a complete impact assessment of every application and role in the
database.

### Verify effective privileges before use

The SQL that creates the role does not verify a live project's ACLs. Run the
following read-only checks as a database administrator after provisioning.
They distinguish the role's attributes and direct memberships from effective
privileges. `has_*_privilege` and `pg_has_role` report effective access,
including grants through `PUBLIC` or role memberships. Review every returned
grant and every `true` result; these checks have not been run against this
project.

Check role attributes and direct memberships first. The role should have no
memberships and no elevated attributes. The second query reports all
transitive inherited memberships and the parent roles' attributes.

```sql
SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolreplication,
       rolbypassrls, rolinherit
FROM pg_roles
WHERE rolname = 'pocket_notes_keepalive';

SELECT parent.rolname AS granted_role, member.rolname AS member_role,
       m.admin_option, m.inherit_option, m.set_option
FROM pg_auth_members AS m
JOIN pg_roles AS parent ON parent.oid = m.roleid
JOIN pg_roles AS member ON member.oid = m.member
WHERE member.rolname = 'pocket_notes_keepalive';

SELECT inherited.rolname AS inherited_role,
       inherited.rolsuper, inherited.rolcreaterole, inherited.rolcreatedb,
       inherited.rolreplication, inherited.rolbypassrls
FROM pg_roles AS inherited
WHERE inherited.rolname <> 'pocket_notes_keepalive'
  AND pg_has_role('pocket_notes_keepalive', inherited.oid, 'MEMBER');
```

Check direct database ACL entries separately from effective database
privileges. In particular, `TEMPORARY` lets a role create temporary tables
and is not needed for `SELECT 1`.

```sql
SELECT d.datname,
       CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE r.rolname END AS grantee,
       a.privilege_type, a.is_grantable
FROM pg_database AS d
CROSS JOIN LATERAL aclexplode(
  COALESCE(d.datacl, acldefault('d', d.datdba))
) AS a
LEFT JOIN pg_roles AS r ON r.oid = a.grantee
WHERE d.datname = 'postgres'
  AND (a.grantee = 0 OR a.grantee = 'pocket_notes_keepalive'::regrole)
ORDER BY grantee, a.privilege_type;

SELECT has_database_privilege(
         'pocket_notes_keepalive', 'postgres', 'CONNECT'
       ) AS can_connect,
       has_database_privilege(
         'pocket_notes_keepalive', 'postgres', 'TEMPORARY'
       ) AS can_create_temp_tables,
       has_database_privilege(
         'pocket_notes_keepalive', 'postgres', 'CREATE'
       ) AS can_create_schemas;
```

Check effective schema, relation, sequence, and function privileges. The
keep-alive role should have no USAGE or CREATE on application schemas, no
table or sequence access, and no function execution outside built-ins needed
for the query. PostgreSQL may provide public-schema USAGE and function
EXECUTE via `PUBLIC`; investigate any `true` result in the project's live
database rather than inferring access from the role's direct ACLs.

```sql
SELECT n.nspname,
       has_schema_privilege('pocket_notes_keepalive', n.oid, 'USAGE') AS can_use,
       has_schema_privilege('pocket_notes_keepalive', n.oid, 'CREATE') AS can_create
FROM pg_namespace AS n
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
ORDER BY n.nspname;

SELECT n.nspname AS schema_name, c.relname AS object_name, c.relkind,
       has_table_privilege('pocket_notes_keepalive', c.oid, 'SELECT') AS can_select,
       has_table_privilege('pocket_notes_keepalive', c.oid, 'INSERT') AS can_insert,
       has_table_privilege('pocket_notes_keepalive', c.oid, 'UPDATE') AS can_update,
       has_table_privilege('pocket_notes_keepalive', c.oid, 'DELETE') AS can_delete,
       has_table_privilege('pocket_notes_keepalive', c.oid, 'TRUNCATE') AS can_truncate,
       has_table_privilege('pocket_notes_keepalive', c.oid, 'MAINTAIN') AS can_maintain
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
ORDER BY n.nspname, c.relname;

SELECT n.nspname AS schema_name, c.relname AS sequence_name,
       has_sequence_privilege('pocket_notes_keepalive', c.oid, 'SELECT') AS can_select,
       has_sequence_privilege('pocket_notes_keepalive', c.oid, 'USAGE') AS can_use,
       has_sequence_privilege('pocket_notes_keepalive', c.oid, 'UPDATE') AS can_update
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind = 'S'
  AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
ORDER BY n.nspname, c.relname;

SELECT n.nspname AS schema_name, p.proname AS function_name,
       has_function_privilege(
         'pocket_notes_keepalive', p.oid, 'EXECUTE'
       ) AS can_execute
FROM pg_proc AS p
JOIN pg_namespace AS n ON n.oid = p.pronamespace
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
ORDER BY n.nspname, p.proname;
```

Only after these checks show no application-schema usage, no application
table or sequence access, no unexpected function execution, no memberships,
and no elevated role attributes should documentation or operators state that
the live role has no application-schema access. A result from role-creation
SQL alone is not verification.

## Manual test and run history

After a repository administrator provisions the role and configures the
GitHub secret and four endpoint variables plus the CA variable, open
**Actions → Supabase Free Plan keep-alive → Run
workflow**, choose the default branch, and dispatch it. A successful job ends
with `Keep-alive query succeeded.` A failed job exits nonzero and reports a
sanitized reason such as missing configuration, invalid endpoint settings,
connection/query failure, timeout, or unexpected result. The workflow does
not print the URL or database error text that might contain sensitive data.

To inspect execution history, open the repository's **Actions** tab, select
**Supabase Free Plan keep-alive**, and review the run time, selected branch,
job status, and step logs. Check that scheduled runs continue to succeed; a
workflow dispatch tests the same path manually.

For a trusted local test, provide the URL and CA file through a secret manager
or other protected environment injection, then run `python3
scripts/keepalive.py` with the endpoint configuration variables set. Do not
place a password or complete URL in command arguments, shell history, source
files, or logs. The URL must be available to the Python process as
`KEEPALIVE_DATABASE_URL`; the host, port, database, username, and CA path must
be supplied using their documented environment variable names.

## Limitations

This is a best-effort activity signal, not a Supabase guarantee. GitHub
scheduled jobs can be delayed or skipped, GitHub or Supabase can have an
outage, and Supabase may change its inactivity rules or determine activity
using additional criteria. A successful `SELECT 1;` therefore cannot promise
that a Free project will never be paused. Check Supabase's current Free Plan
policy and project status independently.
