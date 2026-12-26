-- The owner's watchlist, kept across sessions and releases. Applied 25 Dec 2026. Same owner rule as equity_operations.positions.
BEGIN;
CREATE TABLE equity_operations.watchlist (
    owner_id text NOT NULL CHECK (owner_id ~ '^[0-9a-f]{64}$'),
    ticker text NOT NULL CHECK (ticker ~ '^[A-Z0-9&.\-]{1,32}$'),
    added_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id, ticker)
);
ALTER TABLE equity_operations.watchlist ENABLE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.watchlist FORCE ROW LEVEL SECURITY;
REVOKE ALL ON equity_operations.watchlist FROM PUBLIC,anon,authenticated,service_role,equity_research_collector,quant_app_runtime;
GRANT SELECT,INSERT,DELETE ON equity_operations.watchlist TO quant_app_runtime;
CREATE POLICY watchlist_owner_read ON equity_operations.watchlist FOR SELECT TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
CREATE POLICY watchlist_owner_add ON equity_operations.watchlist FOR INSERT TO quant_app_runtime
    WITH CHECK (owner_id = current_setting('app.position_owner',true));
CREATE POLICY watchlist_owner_remove ON equity_operations.watchlist FOR DELETE TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
COMMIT;
