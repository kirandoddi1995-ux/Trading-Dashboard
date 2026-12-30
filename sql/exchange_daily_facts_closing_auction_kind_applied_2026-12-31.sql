-- quant_app.exchange_daily_facts: one more kind, 'closing_auction' (the last normal price and the auction's price of every F&O stock, one row a day), written by closing_auction.py.
-- Applied 31 Dec 2026 (standing owner approval for SQL). Only widens the list of allowed kinds: no row, grant or policy changes.
ALTER TABLE quant_app.exchange_daily_facts DROP CONSTRAINT exchange_daily_facts_kind_check;
ALTER TABLE quant_app.exchange_daily_facts ADD CONSTRAINT exchange_daily_facts_kind_check CHECK (kind IN (
    'delivery','fo_ban','fo_ban_file','bulk_deal','block_deal','index_add','index_drop','participant_oi',
    'surveillance','price_band','short_sale','lending','mwpl','fo_chain','cash_flow','holder_filing','results_date','pre_open','margin','ex_date','alert','index_close',
    'etf','ipo','currency','notice','owner_trade','closing_auction'));
