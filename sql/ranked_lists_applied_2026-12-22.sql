-- quant_app.ranked_lists: the evening's ranked list per segment (PREREG5_RANKED_LISTS_2026-12-22.md).
-- Applied 22 Dec 2026 (standing owner approval for SQL). Insert-only: the runtime role can insert and read, never update or delete, so a stored list cannot be rewritten after its result is known.
-- Size: about 10 kB a day.
CREATE TABLE IF NOT EXISTS quant_app.ranked_lists (
    lane        text        NOT NULL CHECK (lane IN ('swing','futures','options','sectors','quality')),
    version     text        NOT NULL,
    list_date   date        NOT NULL,
    members     jsonb       NOT NULL CHECK (jsonb_typeof(members) = 'array' AND jsonb_array_length(members) > 0),
    universe    jsonb       NOT NULL CHECK (jsonb_typeof(universe) = 'array'),
    observed_at timestamptz NOT NULL,
    PRIMARY KEY (lane, version, list_date)
);
ALTER TABLE quant_app.ranked_lists ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON quant_app.ranked_lists TO quant_app_runtime;
REVOKE UPDATE ON quant_app.ranked_lists FROM quant_app_runtime;          -- the schema's default privileges had added it
CREATE POLICY ranked_lists_insert ON quant_app.ranked_lists FOR INSERT TO quant_app_runtime WITH CHECK (true);
CREATE POLICY ranked_lists_read ON quant_app.ranked_lists FOR SELECT TO quant_app_runtime USING (true);
