-- quant_app.exchange_daily_facts: one more kind, 'ex_date', written by exchange_extras.py (NSE's market-wide corporate actions: one row per ex-date reached, and one '*' calendar per reading).
-- Applied 23 Dec 2026 (standing owner approval for SQL). Only widens the list of allowed kinds: no row, grant or policy changes.
ALTER TABLE quant_app.exchange_daily_facts DROP CONSTRAINT exchange_daily_facts_kind_check;
ALTER TABLE quant_app.exchange_daily_facts ADD CONSTRAINT exchange_daily_facts_kind_check CHECK (kind IN (
    'delivery','fo_ban','fo_ban_file','bulk_deal','block_deal','index_add','index_drop','participant_oi',
    'surveillance','price_band','short_sale','lending','mwpl','fo_chain','cash_flow','holder_filing','results_date','pre_open','margin','ex_date'));
