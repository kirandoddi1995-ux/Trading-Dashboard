-- Applied 20 Dec 2026 (additive; loosens one check, adds one table). Old code keeps working.
ALTER TABLE quant_app.exchange_daily_facts DROP CONSTRAINT exchange_daily_facts_kind_check;
ALTER TABLE quant_app.exchange_daily_facts ADD CONSTRAINT exchange_daily_facts_kind_check
  CHECK (kind IN ('delivery','fo_ban','fo_ban_file','bulk_deal','block_deal','index_add','index_drop','participant_oi'));
CREATE TABLE IF NOT EXISTS quant_app.macro_series (
  series_id    text             NOT NULL CHECK (series_id ~ '^[A-Z0-9]{1,30}$'),
  obs_date     date             NOT NULL,
  value        double precision NOT NULL CHECK (value = value AND value > -1e12 AND value < 1e12),
  available_at timestamptz      NOT NULL,
  source       text             NOT NULL,
  observed_at  timestamptz      NOT NULL,
  PRIMARY KEY (series_id, obs_date)
);
ALTER TABLE quant_app.macro_series ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON quant_app.macro_series TO quant_app_runtime;
CREATE POLICY macro_series_insert ON quant_app.macro_series FOR INSERT TO quant_app_runtime WITH CHECK (true);
CREATE POLICY macro_series_read ON quant_app.macro_series FOR SELECT TO quant_app_runtime USING (true);
