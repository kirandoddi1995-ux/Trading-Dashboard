-- quant_app.ranked_lists: one more lane, 'intraday', written by intraday_list.py (PREREG6_INTRADAY_LIST_2026-12-23.md): one row a session, about 10 kB.
-- Applied 23 Dec 2026 (standing owner approval for SQL). Only widens the list of allowed lanes: no row, grant or policy changes; the table stays insert-only for the runtime role.
ALTER TABLE quant_app.ranked_lists DROP CONSTRAINT ranked_lists_lane_check;
ALTER TABLE quant_app.ranked_lists ADD CONSTRAINT ranked_lists_lane_check CHECK (lane IN ('swing','futures','options','sectors','quality','intraday'));
