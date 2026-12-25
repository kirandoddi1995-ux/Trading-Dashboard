-- Why the owner bought a stock, what must stay true, and his own checklist answers. Applied 25 Dec 2026. Same owner rule as equity_operations.watchlist.
-- Insert only: a changed note is a new row, so the first reason can always be read again.
BEGIN;
CREATE TABLE equity_operations.holding_notes (
    owner_id text NOT NULL CHECK (owner_id ~ '^[0-9a-f]{64}$'),
    ticker text NOT NULL CHECK (ticker ~ '^[A-Z0-9&.\-]{1,32}$'),
    saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 2000),
    must_hold text NOT NULL CHECK (length(must_hold) BETWEEN 1 AND 2000),
    look_again date NOT NULL,
    answers jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(answers) = 'object' AND pg_column_size(answers) <= 70000),
    PRIMARY KEY (owner_id, ticker, saved_at)
);
ALTER TABLE equity_operations.holding_notes ENABLE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.holding_notes FORCE ROW LEVEL SECURITY;
REVOKE ALL ON equity_operations.holding_notes FROM PUBLIC,anon,authenticated,service_role,equity_research_collector,quant_app_runtime;
GRANT SELECT,INSERT ON equity_operations.holding_notes TO quant_app_runtime;
CREATE POLICY holding_notes_owner_read ON equity_operations.holding_notes FOR SELECT TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
CREATE POLICY holding_notes_owner_add ON equity_operations.holding_notes FOR INSERT TO quant_app_runtime
    WITH CHECK (owner_id = current_setting('app.position_owner',true));
COMMIT;
