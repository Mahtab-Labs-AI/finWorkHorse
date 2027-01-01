"""security_for_option(): how an import adds an option contract, and the indexes that have options
(#292, ADR-0012 decision 10).

Revision ID: 0018
Revises: 0017
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = "public.security_for_option(text, date, numeric, text, date)"
# Each index, and the symbols that its options trade or traded under (SPXPM until May 2017). Only a
# migration adds to this list. As TICKER rows they also stop security_for_ticker from adding one of
# them as a stock. The exchanges' specifications and filings give each a multiplier of 100.
INDEXES = {
    "SPX": ("S&P 500 Index", ("SPX", "SPXO", "SPXPM", "SPXW")),
    "XSP": ("Mini-SPX Index", ("XSP",)),
    "NDX": ("Nasdaq-100 Index", ("NDX", "NDXP")),
    "XND": ("Nasdaq-100 Micro Index", ("XND",)),
    "RUT": ("Russell 2000 Index", ("RUT", "RUTW")),
    "MRUT": ("Mini-Russell 2000 Index", ("MRUT",)),
    "DJX": ("Dow Jones Industrial Average, 1/100", ("DJX", "DJXW")),
    "OEX": ("S&P 100 Index", ("OEX", "XEO")),
    "VIX": ("Cboe Volatility Index", ("VIX", "VIXW")),
}
ADD_INDEX = """
    WITH added AS (
        INSERT INTO public.securities (ticker, name, asset_type, multiplier)
        SELECT :ticker, :name, 'index', 1 WHERE NOT EXISTS (
            SELECT FROM public.securities WHERE asset_type = 'index' AND ticker = :ticker)
        RETURNING id)
    INSERT INTO public.security_identifiers (security_id, id_type, value, source, verified)
    SELECT added.id, 'TICKER', root, 'market_data', true FROM added, unnest(:roots) AS root
"""
TAKEN = """
    SELECT string_agg(DISTINCT i.value, ', ')
      FROM public.security_identifiers AS i JOIN public.securities AS s ON s.id = i.security_id
     WHERE i.id_type = 'TICKER' AND i.value = ANY(:roots)
       AND (s.asset_type = 'index' AND s.ticker = :ticker) IS NOT TRUE
"""
# Every user sees what this adds, so it takes only the terms of the contract and never text from a
# file. The name and the OCC symbol are made here. Null means that a person must decide.
CREATE_FUNCTION = r"""
    CREATE FUNCTION public.security_for_option(
        root text, expiry date, strike numeric, option_right text, trade_date date) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
    AS $$
    DECLARE
        found_id uuid;
        underlyings uuid[];
        is_index boolean;
        occ text;
    BEGIN
        IF trade_date IS NULL THEN
            RAISE EXCEPTION 'security_for_option: trade_date must not be null'
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        -- As in security_for_ticker: any other level would miss what the other session committed.
        IF current_setting('transaction_isolation') <> 'read committed' THEN
            RAISE EXCEPTION 'security_for_option: the transaction must be READ COMMITTED'
                USING ERRCODE = 'invalid_transaction_state';
        END IF;
        -- No digit in the root: the exchange marks an adjusted contract with one, as in ABC1.
        IF (root ~ '^[A-Z]{1,5}(\.[A-Z])?$') IS NOT TRUE
           OR (option_right IN ('C', 'P')) IS NOT TRUE
           OR (strike > 0 AND strike < 100000 AND strike = round(strike, 3)) IS NOT TRUE
           OR isfinite(expiry) IS NOT TRUE THEN
            RETURN NULL;
        END IF;

        SELECT array_agg(DISTINCT s.id), bool_or(s.asset_type = 'index')
          INTO underlyings, is_index
          FROM public.security_identifiers AS i JOIN public.securities AS s ON s.id = i.security_id
         WHERE i.id_type = 'TICKER' AND i.value = security_for_option.root
           AND daterange(i.valid_from, i.valid_to) @> security_for_option.trade_date
           AND s.asset_type IN ('stock', 'etf', 'fund', 'index');
        IF cardinality(underlyings) IS DISTINCT FROM 1 THEN
            RETURN NULL;
        END IF;

        occ := rpad(replace(root, '.', ''), 6) || to_char(expiry, 'YYMMDD') || option_right
               || lpad((strike * 1000)::bigint::text, 8, '0');
        -- Class 4 is this function's own (docs/data-model.md, "Advisory locks").
        PERFORM pg_advisory_xact_lock(4, hashtext(occ));

        SELECT i.security_id INTO found_id FROM public.security_identifiers AS i
         WHERE i.id_type = 'OCC' AND i.value = occ
           AND daterange(i.valid_from, i.valid_to) @> security_for_option.trade_date;
        IF found_id IS NOT NULL THEN
            -- It can be another company's, adjusted, or 100 years older: the symbol has 2 digits
            RETURN (SELECT s.id FROM public.securities AS s
                     WHERE s.id = found_id AND s.underlying_id = underlyings[1]
                       AND s.multiplier = 100 AND s.expiry = security_for_option.expiry);
        END IF;
        -- These limits are only for a new contract, so a late row still finds its own.
        IF trade_date > current_date + 1  -- It can be tomorrow already where the user is
           OR expiry < trade_date - 10  -- A broker can book an expiry some days late
           OR expiry > trade_date + make_interval(years => CASE WHEN is_index THEN 15 ELSE 4 END)
           OR extract(isodow FROM expiry) = 7
           -- Standard options expired on a Saturday until 2015, and a few later.
           OR (extract(isodow FROM expiry) = 6 AND expiry >= DATE '2018-01-01')
           OR EXISTS (SELECT FROM public.security_identifiers AS i
                       WHERE i.id_type = 'OCC' AND i.value = occ) THEN
            RETURN NULL;
        END IF;

        INSERT INTO public.securities AS s
            (name, asset_type, multiplier, occ_symbol, underlying_id, strike, expiry, option_right)
        VALUES (concat_ws(' ', root, to_char(expiry, 'YYYY-MM-DD'), trim_scale(strike),
                          option_right), 'option', 100, occ, underlyings[1],
                strike, expiry, option_right)
        RETURNING s.id INTO found_id;
        INSERT INTO public.security_identifiers (security_id, id_type, value, source)
        VALUES (found_id, 'OCC', occ, 'broker_file');
        RETURN found_id;
    END
    $$
"""


def add_indexes(conn: sa.Connection) -> None:
    """An index that is there already, from before a downgrade, stays as it is."""
    for ticker, (name, roots) in INDEXES.items():
        values = {"ticker": ticker, "name": name, "roots": list(roots)}
        types = sa.bindparam("roots", type_=sa.ARRAY(sa.Text()))
        if taken := conn.scalar(sa.text(TAKEN).bindparams(types), values):
            raise RuntimeError(f"{taken} belongs to another security. Correct that first (#292).")
        conn.execute(sa.text(ADD_INDEX).bindparams(types), values)


def upgrade() -> None:
    add_indexes(op.get_bind())
    op.execute(CREATE_FUNCTION)
    op.execute(f"REVOKE EXECUTE ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO fwh_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCTION}")  # The indexes stay: saved contracts can need them
