"""auth_resolve_user, and fwh_app no longer writes identities (ADR-0012 decisions 1 to 4).

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

from alembic import op

from api.db.rls import FULL_DML, set_app_grants

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Inside the SECURITY DEFINER function current_user is fwh_owner, so these apply there and never to
# fwh_app. Each grants only what the resolver does: it never updates users.
POLICIES = (
    ("users", "auth_resolver_select", "SELECT", "USING (true)"),
    ("users", "auth_resolver_insert", "INSERT", "WITH CHECK (true)"),
    ("user_identities", "auth_resolver_select", "SELECT", "USING (true)"),
    ("user_identities", "auth_resolver_insert", "INSERT", "WITH CHECK (true)"),
    ("user_identities", "auth_resolver_update", "UPDATE", "USING (true) WITH CHECK (true)"),
)
CANONICAL_ISSUER = r"^https://\S+$"
RESOLVER = "public.auth_resolve_user(text, text, text)"
# Parameters share their names with columns, so they are qualified with the function's name wherever
# a column is in scope. Types are qualified too: an empty search_path still finds pg_temp's types
# first, so a caller's temporary domain named uuid could run its CHECK as fwh_owner. Error messages
# name the rule, never the value.
CREATE_RESOLVER = rf"""
    CREATE FUNCTION public.auth_resolve_user(issuer text, subject text, email text) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
    AS $$
    DECLARE
        resolved pg_catalog.uuid;
    BEGIN
        IF issuer IS NULL OR issuer !~ '{CANONICAL_ISSUER}' THEN
            RAISE EXCEPTION 'auth_resolve_user: issuer must be a canonical https URL'
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        IF subject IS NULL OR btrim(subject) = '' THEN
            RAISE EXCEPTION 'auth_resolve_user: subject must not be blank'
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        IF email IS NULL OR btrim(email) = '' THEN
            RAISE EXCEPTION 'auth_resolve_user: email must not be blank'
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        -- Any other level takes its snapshot before the lock wait, so it would miss the identity
        -- that the session it waited for has just committed.
        IF current_setting('transaction_isolation') <> 'read committed' THEN
            RAISE EXCEPTION 'auth_resolve_user: the transaction must be READ COMMITTED'
                USING ERRCODE = 'invalid_transaction_state';
        END IF;

        -- Serializes first sign-ins of one identity. Class 1 is the resolver's own
        -- (docs/data-model.md, "Advisory locks").
        PERFORM pg_advisory_xact_lock(
            1, hashtext(jsonb_build_array(issuer, subject)::pg_catalog.text));

        UPDATE public.user_identities AS i
           SET email = auth_resolve_user.email, email_verified = true, last_login_at = now()
         WHERE i.issuer = auth_resolve_user.issuer AND i.subject = auth_resolve_user.subject
        RETURNING i.user_id INTO resolved;
        IF resolved IS NULL THEN
            -- users.email is set here only; later sign-ins refresh just the identity's email.
            INSERT INTO public.users AS u (email) VALUES (auth_resolve_user.email)
            RETURNING u.id INTO resolved;
            INSERT INTO public.user_identities
                (user_id, issuer, subject, email, email_verified, last_login_at)
            VALUES (resolved, auth_resolve_user.issuer, auth_resolve_user.subject,
                    auth_resolve_user.email, true, now());
        END IF;
        RETURN resolved;
    END
    $$
"""


# 0003's uuidv7() with its result type qualified, for the same reason: the id defaults run it as
# fwh_owner inside the resolver. {} is the type's schema, so the downgrade restores 0003's exactly.
UUIDV7 = """
    CREATE OR REPLACE FUNCTION public.uuidv7() RETURNS uuid
    LANGUAGE sql VOLATILE PARALLEL SAFE SET search_path = ''
    AS $$
        SELECT encode(set_bit(set_bit(
                 overlay(uuid_send(gen_random_uuid())
                         PLACING substring(
                           int8send(floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint)
                           FROM 3)
                         FROM 1 FOR 6),
               52, 1), 53, 1), 'hex')::{}uuid
    $$
"""


def upgrade() -> None:
    for table, name, command, rule in POLICIES:
        op.execute(f"CREATE POLICY {name} ON public.{table} FOR {command} TO fwh_owner {rule}")
    # This check must come after the policies: under forced RLS fwh_owner sees no rows without
    # them. The upgrade is one transaction, so refusing here still changes nothing, and the lock
    # CREATE POLICY took keeps new rows out until the constraint is in place.
    bad = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM public.user_identities WHERE issuer !~ '{CANONICAL_ISSUER}'"
    )
    if count := bad.scalar_one():
        raise RuntimeError(
            f"0004: {count} user_identities row(s) have an issuer that is not a canonical https "
            "URL. Correct or remove them as the database superuser, then retry."
        )
    op.execute(
        "ALTER TABLE public.user_identities ADD CONSTRAINT user_identities_issuer_https_ck "
        f"CHECK (issuer ~ '{CANONICAL_ISSUER}')"
    )
    op.execute(UUIDV7.format("pg_catalog."))
    op.execute(CREATE_RESOLVER)
    op.execute(f"REVOKE EXECUTE ON FUNCTION {RESOLVER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RESOLVER} TO fwh_app")
    # Only the resolver writes identities, so no app bug can claim someone's first sign-in.
    set_app_grants("users", ("SELECT", "UPDATE (settings)"))
    set_app_grants("user_identities", ("SELECT",))


def downgrade() -> None:
    for table in ("users", "user_identities"):
        set_app_grants(table, FULL_DML)
    op.execute(f"DROP FUNCTION {RESOLVER}")
    op.execute(UUIDV7.format(""))
    op.execute("ALTER TABLE public.user_identities DROP CONSTRAINT user_identities_issuer_https_ck")
    for table, name, _, _ in POLICIES:
        op.execute(f"DROP POLICY {name} ON public.{table}")
