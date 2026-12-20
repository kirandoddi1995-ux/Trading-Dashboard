-- quant_app.exchange_daily_facts: NSE's free daily files (delivery %, F&O ban, bulk/block deals, NIFTY 500 changes).
-- Applied 20 Dec 2026 (standing owner approval for SQL). Insert-only, like fundamental_filings: the runtime role can insert and read, never update or delete.
-- Size: about 500 delivery rows a day (NIFTY 500 only), about 15 MB a year; storage stop line is 476 MB.
CREATE TABLE IF NOT EXISTS quant_app.exchange_daily_facts (
    kind        text        NOT NULL CHECK (kind IN ('delivery','fo_ban','fo_ban_file','bulk_deal','block_deal','index_add','index_drop')),
    trade_date  date        NOT NULL,
    symbol      text        NOT NULL CHECK (symbol ~ '^([A-Z0-9&_.-]{1,20}|\*)$'),
    key         text        NOT NULL DEFAULT '',
    value       numeric,
    qty         numeric,
    detail      jsonb,
    source      text        NOT NULL,
    observed_at timestamptz NOT NULL,
    PRIMARY KEY (kind, trade_date, symbol, key)
);
CREATE INDEX IF NOT EXISTS exchange_daily_facts_symbol_date ON quant_app.exchange_daily_facts (symbol, trade_date);
ALTER TABLE quant_app.exchange_daily_facts ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON quant_app.exchange_daily_facts TO quant_app_runtime;
CREATE POLICY exchange_daily_facts_insert ON quant_app.exchange_daily_facts FOR INSERT TO quant_app_runtime WITH CHECK (true);
CREATE POLICY exchange_daily_facts_read ON quant_app.exchange_daily_facts FOR SELECT TO quant_app_runtime USING (true);
