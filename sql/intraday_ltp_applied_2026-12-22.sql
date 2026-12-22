-- Applied 22 Dec 2026 (additive: one new table; no existing table touched). Rows older than 7 days are deleted by intraday_ltp.py itself.
CREATE TABLE IF NOT EXISTS quant_app.intraday_ltp (
  instrument_key text             NOT NULL CHECK (length(instrument_key) BETWEEN 3 AND 80),
  observed_at    timestamptz      NOT NULL,
  last_price     double precision NOT NULL CHECK (last_price > 0 AND last_price < 1e7),
  prev_close     double precision CHECK (prev_close IS NULL OR (prev_close > 0 AND prev_close < 1e7)),
  volume         bigint           CHECK (volume IS NULL OR volume >= 0),
  PRIMARY KEY (instrument_key, observed_at)
);
CREATE INDEX IF NOT EXISTS intraday_ltp_observed_at_idx ON quant_app.intraday_ltp (observed_at);
ALTER TABLE quant_app.intraday_ltp ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, DELETE ON quant_app.intraday_ltp TO quant_app_runtime;
CREATE POLICY intraday_ltp_insert ON quant_app.intraday_ltp FOR INSERT TO quant_app_runtime WITH CHECK (true);
CREATE POLICY intraday_ltp_read ON quant_app.intraday_ltp FOR SELECT TO quant_app_runtime USING (true);
CREATE POLICY intraday_ltp_prune ON quant_app.intraday_ltp FOR DELETE TO quant_app_runtime USING (observed_at < now() - interval '6 days');
