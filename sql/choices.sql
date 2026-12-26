-- The owner's money and limits, one row an owner. Applied 26 Dec 2026. Same owner rule as equity_operations.positions.
BEGIN;
CREATE TABLE equity_operations.choices (
    owner_id text PRIMARY KEY CHECK (owner_id ~ '^[0-9a-f]{64}$'),
    choices jsonb NOT NULL CHECK (jsonb_typeof(choices) = 'object' AND length(choices::text) <= 2000),
    saved_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE equity_operations.choices ENABLE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.choices FORCE ROW LEVEL SECURITY;
REVOKE ALL ON equity_operations.choices FROM PUBLIC,anon,authenticated,service_role,equity_research_collector,quant_app_runtime;
GRANT SELECT,INSERT,UPDATE ON equity_operations.choices TO quant_app_runtime;
CREATE POLICY choices_owner_read ON equity_operations.choices FOR SELECT TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
CREATE POLICY choices_owner_add ON equity_operations.choices FOR INSERT TO quant_app_runtime
    WITH CHECK (owner_id = current_setting('app.position_owner',true));
CREATE POLICY choices_owner_change ON equity_operations.choices FOR UPDATE TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true)) WITH CHECK (owner_id = current_setting('app.position_owner',true));
COMMIT;
