"""security_for_ticker(): how an import adds a stock, ETF or fund (#176, ADR-0012 decision 9).

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = "public.security_for_ticker(text, text, text, date)"
# Every user sees what this adds, so it takes only facts about the listing, never text such as a
# name. Null means that a person must decide. Parameters share their names with columns, so they
# are qualified with the function's name wherever a column is in scope.
CREATE_FUNCTION = r"""
    CREATE FUNCTION public.security_for_ticker(
        ticker text, exchange text, asset_type text, trade_date date) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
    AS $$
    DECLARE
        found_id uuid;
        candidates uuid[];
        exact uuid[];
        dates daterange;
    BEGIN
        IF asset_type IS NULL OR asset_type NOT IN ('stock', 'etf', 'fund') THEN
            RAISE EXCEPTION 'security_for_ticker: asset_type must be stock, etf or fund'
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        IF trade_date IS NULL THEN
            RAISE EXCEPTION 'security_for_ticker: trade_date must not be null'
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        -- Any other level takes its snapshot before the lock wait, so it would miss the security
        -- that the session it waited for has just committed.
        IF current_setting('transaction_isolation') <> 'read committed' THEN
            RAISE EXCEPTION 'security_for_ticker: the transaction must be READ COMMITTED'
                USING ERRCODE = 'invalid_transaction_state';
        END IF;
        -- AAPL, ABCpA or BRK.B. No digits, and only known exchange codes (ISO 10383), so a
        -- licensed CUSIP or ISIN can't become public.
        IF (ticker ~ '^[A-Z]{1,5}(p[A-Z]?|\.[A-Z])?$') IS NOT TRUE
           OR exchange NOT IN
              ('XNAS', 'XNYS', 'XASE', 'ARCX', 'BATS', 'IEXG', 'OTCM') THEN
            RETURN NULL;
        END IF;

        -- Class 2 is this function's own (docs/data-model.md, "Advisory locks").
        PERFORM pg_advisory_xact_lock(2, hashtext(ticker));

        -- An index is never a holding, so it is never a match.
        SELECT array_agg(DISTINCT i.security_id),
               array_agg(i.security_id) FILTER (WHERE i.exchange = security_for_ticker.exchange)
          INTO candidates, exact
          FROM public.security_identifiers AS i JOIN public.securities AS s ON s.id = i.security_id
         WHERE i.id_type = 'TICKER' AND i.value = security_for_ticker.ticker
           AND daterange(i.valid_from, i.valid_to) @> security_for_ticker.trade_date
           AND s.asset_type IN ('stock', 'etf', 'fund');
        IF exact IS NOT NULL THEN
            RETURN exact[1];  -- One at most: public rows never overlap
        END IF;
        IF cardinality(candidates) = 1 THEN
            found_id := candidates[1];
            IF security_for_ticker.exchange IS NULL THEN
                RETURN found_id;
            END IF;
            -- Only a row without an exchange can match a file that names one.
            SELECT daterange(i.valid_from, i.valid_to) INTO dates
              FROM public.security_identifiers AS i
             WHERE i.id_type = 'TICKER' AND i.value = security_for_ticker.ticker
               AND i.security_id = found_id AND i.exchange IS NULL
               AND daterange(i.valid_from, i.valid_to) @> security_for_ticker.trade_date;
            -- While that row applies, the file's exchange must agree with every other one recorded.
            -- An index's matters only if it is the same: rows can't overlap, so the file's could
            -- not be remembered.
            IF dates IS NULL
               OR EXISTS (SELECT FROM public.securities AS s
                           WHERE s.id = found_id AND s.exchange <> security_for_ticker.exchange)
               OR EXISTS (SELECT FROM public.security_identifiers AS i
                            JOIN public.securities AS s ON s.id = i.security_id
                           WHERE i.id_type = 'TICKER' AND i.value = security_for_ticker.ticker
                             AND daterange(i.valid_from, i.valid_to) && dates
                             AND CASE WHEN i.exchange = security_for_ticker.exchange
                                      THEN i.security_id <> found_id
                                      ELSE i.exchange IS NOT NULL
                                           AND s.asset_type IN ('stock', 'etf', 'fund') END) THEN
                RETURN NULL;
            END IF;
            -- Remember the first exchange a file names, so that a different one needs review. That
            -- file may be the wrong one: a call without an exchange still finds the security.
            INSERT INTO public.security_identifiers
                (security_id, id_type, value, exchange, valid_from, valid_to, source)
            SELECT found_id, 'TICKER', security_for_ticker.ticker, security_for_ticker.exchange,
                   lower(dates), upper(dates), 'broker_file'
             WHERE NOT EXISTS (SELECT FROM public.security_identifiers AS i
                                WHERE i.id_type = 'TICKER' AND i.value = security_for_ticker.ticker
                                  AND i.exchange = security_for_ticker.exchange
                                  AND daterange(i.valid_from, i.valid_to) && dates);
            RETURN found_id;
        END IF;
        IF EXISTS (SELECT FROM public.security_identifiers AS i
                    WHERE i.id_type = 'TICKER' AND i.value = security_for_ticker.ticker) THEN
            RETURN NULL;
        END IF;

        INSERT INTO public.securities AS s (ticker, name, asset_type, exchange, multiplier)
        VALUES (security_for_ticker.ticker, security_for_ticker.ticker,
                security_for_ticker.asset_type, security_for_ticker.exchange, 1)
        RETURNING s.id INTO found_id;
        INSERT INTO public.security_identifiers (security_id, id_type, value, exchange, source)
        VALUES (found_id, 'TICKER', security_for_ticker.ticker, security_for_ticker.exchange,
                'broker_file');
        RETURN found_id;
    END
    $$
"""


def upgrade() -> None:
    op.execute(CREATE_FUNCTION)
    op.execute(f"REVOKE EXECUTE ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO fwh_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCTION}")
