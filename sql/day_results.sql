-- What the owner made or lost on a day in trades the journal does not know (futures, options, another broker), as he types it. One row a day; the last typed figure stands. Same owner rule as equity_operations.choices.
BEGIN;
CREATE TABLE equity_operations.day_results (
    owner_id text NOT NULL CHECK (owner_id ~ '^[0-9a-f]{64}$'),
    day date NOT NULL CHECK (day >= DATE '2026-01-01'),
    amount numeric(14,2) NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id, day)
);
ALTER TABLE equity_operations.day_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.day_results FORCE ROW LEVEL SECURITY;
REVOKE ALL ON equity_operations.day_results FROM PUBLIC,anon,authenticated,service_role,equity_research_collector,quant_app_runtime;
GRANT SELECT,INSERT,UPDATE ON equity_operations.day_results TO quant_app_runtime;
CREATE POLICY day_results_owner_read ON equity_operations.day_results FOR SELECT TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
CREATE POLICY day_results_owner_add ON equity_operations.day_results FOR INSERT TO quant_app_runtime
    WITH CHECK (owner_id = current_setting('app.position_owner',true));
CREATE POLICY day_results_owner_change ON equity_operations.day_results FOR UPDATE TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true))
    WITH CHECK (owner_id = current_setting('app.position_owner',true));
COMMIT;
