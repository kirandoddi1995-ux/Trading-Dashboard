-- The owner's own practice trades with pretend money. Same owner rule as equity_operations.watchlist. A trade is never changed afterwards: it can only be ended once.
BEGIN;
CREATE TABLE equity_operations.practice_trades (
    trade_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id text NOT NULL CHECK (owner_id ~ '^[0-9a-f]{64}$'),
    kind text NOT NULL CHECK (kind IN ('share','future','option')),
    label text NOT NULL CHECK (length(label) BETWEEN 1 AND 80),
    instrument_key text NOT NULL CHECK (length(instrument_key) BETWEEN 3 AND 80),
    bought_first boolean NOT NULL,
    units integer NOT NULL CHECK (units > 0),
    entry numeric(14,4) NOT NULL CHECK (entry > 0),
    entered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    behind_key text CHECK (length(behind_key) BETWEEN 3 AND 80),
    expiry date,
    strike numeric(14,2) CHECK (strike > 0),
    is_call boolean,
    leave numeric(14,4) CHECK (leave >= 0),
    left_at timestamptz,
    CHECK ((leave IS NULL) = (left_at IS NULL)),
    CHECK ((kind = 'share') = (expiry IS NULL) AND (kind = 'share') = (behind_key IS NULL)),
    CHECK ((kind = 'option') = (strike IS NOT NULL) AND (kind = 'option') = (is_call IS NOT NULL)),
    CHECK (bought_first OR kind = 'future')
);
CREATE INDEX practice_trades_owner ON equity_operations.practice_trades (owner_id, entered_at DESC);
ALTER TABLE equity_operations.practice_trades ENABLE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.practice_trades FORCE ROW LEVEL SECURITY;
REVOKE ALL ON equity_operations.practice_trades FROM PUBLIC,anon,authenticated,service_role,equity_research_collector,quant_app_runtime;
GRANT SELECT,INSERT ON equity_operations.practice_trades TO quant_app_runtime;
GRANT UPDATE (leave,left_at) ON equity_operations.practice_trades TO quant_app_runtime;
CREATE POLICY practice_trades_owner_read ON equity_operations.practice_trades FOR SELECT TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
CREATE POLICY practice_trades_owner_add ON equity_operations.practice_trades FOR INSERT TO quant_app_runtime
    WITH CHECK (owner_id = current_setting('app.position_owner',true) AND left_at IS NULL);
CREATE POLICY practice_trades_owner_end ON equity_operations.practice_trades FOR UPDATE TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true) AND left_at IS NULL)
    WITH CHECK (owner_id = current_setting('app.position_owner',true) AND left_at IS NOT NULL);
COMMIT;
