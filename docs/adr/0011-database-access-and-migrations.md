# ADR-0011: Database access, roles and migrations

- Status: proposed
- Date: 2026-11-29

## Context

ADR-0002 fixes PostgreSQL 16, SQLAlchemy 2 and Alembic. ADR-0009 fixes the schema conventions: forced row-level security, the `fwh_owner` and `fwh_app` roles, and one migration helper. Neither says which driver to use, where migrations live, how the roles come into being, or how CI proves a migration is safe. #37 writes the first migration, so these choices are needed now.

## Decision

1. **Stack.** SQLAlchemy 2 with psycopg 3 (binary wheels). URLs use `postgresql+psycopg://`, and the role bootstrap uses psycopg directly. ADR-0006 already bans these imports in `analytics/`.
2. **Layout.** `alembic.ini` sits at the repo root. Migrations live in `api/migrations/versions/` with numbered revision IDs (`0001`, `0002`, …), and `env.py` reads `DATABASE_URL`, runs online only, and uses the ADR-0009 rule 11 naming conventions from `api/db/naming.py`.
3. **Roles come from a bootstrap, never from a migration.** Roles and passwords are cluster-wide, shared by every database on the server, so `downgrade base` must never drop or change them. `api/db/roles.py` runs as the superuser:
   - It **creates** a missing role with `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS` and its password from the environment.
   - **The password never reaches the server.** `CREATE ROLE` carries a SCRAM-SHA-256 verifier computed on the client by libpq, not the plaintext. The bootstrap connection also turns off every way PostgreSQL 16 logs statement text: `log_statement`, the duration and sampled-duration settings, `log_statement_sample_rate`, `log_transaction_sample_rate` and `log_min_error_statement`. These are set as startup options, because the transaction sample is decided when a transaction begins, so a `SET LOCAL` inside it comes too late. `bootstrap` refuses a connection where any of them could log.
   - It **never alters** an existing role. It checks it, and stops with an error if the role has any of those attributes, can't log in, or **belongs to any role**. A membership would let `fwh_app` act as `fwh_owner`, and the table owner can turn row-level security off.
   - It grants `CONNECT`, schema `USAGE`, and schema `CREATE` to `fwh_owner` only, on the one database it is run against. *Added with migration 0007:* `fwh_owner` also gets `CREATE` on that database, so a migration can install a trusted extension in the `extensions` schema. `fwh_app` has no access to that schema and doesn't need it. *Added with migration 0010:* it revokes `TEMPORARY` on that database from PUBLIC and both roles, so nobody but a superuser or the database's owner can create temporary objects there (ADR-0012 decision 8).
4. **Who connects as what.** Migrations run as `fwh_owner`, which owns the tables. The API and workers run as `fwh_app`, which owns nothing. Forced RLS applies even to the owner.
5. **Tenant scope.** `api/db/rls.py` is the one helper. It enables and forces RLS, creates the `tenant_isolation` policy on `NULLIF(current_setting('app.user_id', true), '')::uuid`, and grants DML to `fwh_app`. `NULLIF` matters because a pooled connection reads the setting as `''` after a `SET LOCAL` transaction ends. Without it, `''::uuid` would raise an error instead of matching no rows. Each transaction sets the user with `api.db.session.set_current_user`, which is `set_config('app.user_id', …, true)`, the bindable form of `SET LOCAL`.
6. **Database tests and `make migrations-check`.** Tests that need a database are marked `db`. The default pytest run leaves them out. `api/db/check.py`:
   - takes only a superuser URL for a database whose name ends in `_test`, with no query string, and requires that database to be empty, because after a failed run the upgrades would otherwise start from a migrated schema and test nothing;
   - bootstraps the roles, confirming that a second pass changes no password;
   - upgrades one revision at a time as `fwh_owner`, taking a catalog snapshot before each migration runs (ADR-0012);
   - runs the `db` tests as `fwh_app`, requiring at least one pass and no skips, failures or errors, read from the JUnit report;
   - runs the `owner` tests as `fwh_owner` the same way, with the `fwh_app` URL too, so a test can create a shared row as the owner and try it as the app. The owner URL is built inside the checker and is never in `.env.example`, compose or CI configuration (ADR-0012);
   - downgrades one revision at a time, requiring the catalog after each downgrade to equal that migration's snapshot (ADR-0012). The snapshot covers relations (with `reloptions` and view definitions), columns and their defaults, constraints, indexes, policies, functions, triggers, standalone types (with a domain's NOT NULL and DEFAULT) and enum labels, schemas, extensions, effective ACLs and default privileges. It does not cover comments or sequence parameters;
   - checks that `public` holds nothing but an empty `alembic_version`: no relation, standalone composite type or other type, function, or default privilege, and that no other schema or extension is left;
   - runs the `checker`-marked tests of the checker and the bootstrap as the superuser (with the owner URL too, for the tests that run `alembic` as `fwh_owner`; the superuser URL already gives that pass more than the owner URL does), then checks that the database is empty again.

   It fails if there are no migrations. It never prints a URL or a password, and each child process gets only the database URLs it needs. `env.py` refuses to run as anyone but `fwh_owner`.

## Consequences

- A role keeps the password it was created with. Changing it means running `ALTER ROLE` by hand, and the bootstrap then needs the new value to sign in. A test run on a shared cluster can't reset the development credentials.
- Running `migrations-check` against a cluster whose roles have other passwords fails at sign-in with a clear message. CI uses its own Postgres service, so it always starts clean.
- `SECURITY DEFINER` functions owned by `fwh_owner` are still subject to forced RLS. ADR-0012 gives `auth_resolve_user` (ADR-0007) its access through owner-only policies on the two identity tables.
- IDs are UUIDv7 from a database default (ADR-0012). That ADR also adds the step-down catalog check and the `owner` test pass to `make migrations-check`.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Create the roles in migration 0001 | `downgrade base` would drop roles that other databases on the cluster use, and a migration can't hold passwords |
| Bootstrap with `ALTER ROLE` on every run | Resets the development passwords whenever a test database on the same cluster is checked |
| asyncpg | More setup for Alembic. RLS works the same with either driver, so the sync driver keeps migrations and tooling simple |
| Skip database tests when no database is configured | A suite that silently skips proves nothing, so a missing configuration fails instead |
