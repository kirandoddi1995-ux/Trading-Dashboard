-- The program's paper trades of the running session, one row a day and model, written while the market is open (live_paper.py). Pretend money. The day's figures go to quant_app.ranked_lists at the end.
BEGIN;
CREATE TABLE quant_app.live_paper (
    trade_date date NOT NULL,
    model text NOT NULL CHECK (model ~ '^[a-z_]{2,40}$'),
    trades jsonb NOT NULL CHECK (jsonb_typeof(trades) = 'array' AND jsonb_array_length(trades) <= 600),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (trade_date, model)
) WITH (autovacuum_vacuum_scale_factor = 0, autovacuum_vacuum_threshold = 300, toast.autovacuum_vacuum_scale_factor = 0, toast.autovacuum_vacuum_threshold = 1000);
ALTER TABLE quant_app.live_paper ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON quant_app.live_paper FROM PUBLIC,anon,authenticated,service_role,equity_research_collector,quant_app_runtime;
GRANT SELECT,INSERT,UPDATE ON quant_app.live_paper TO quant_app_runtime;
CREATE POLICY live_paper_read ON quant_app.live_paper FOR SELECT TO quant_app_runtime USING (true);
CREATE POLICY live_paper_add ON quant_app.live_paper FOR INSERT TO quant_app_runtime WITH CHECK (trade_date = (clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date);
CREATE POLICY live_paper_change ON quant_app.live_paper FOR UPDATE TO quant_app_runtime USING (trade_date = (clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date) WITH CHECK (trade_date = (clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date);
COMMIT;
