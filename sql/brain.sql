-- The brain: what the nightly checks found, what was done about it, and what each night did. Written by the nightly job (quant_app_runtime) and by the builder (Claude, as the project's own role); read by the page "The brain".
-- No row is ever deleted. An item's name stays, so a fault that comes back opens its old line again.
BEGIN;
CREATE TABLE quant_app.brain_items (
    item text PRIMARY KEY CHECK (item ~ '^[a-z]+:[A-Za-z0-9_.:/ -]{1,120}$'),
    kind text NOT NULL CHECK (kind IN ('fault','missing','idea')),
    words text NOT NULL CHECK (length(words) BETWEEN 3 AND 600),
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open','mended','gone','left')),
    answer text CHECK (length(answer) <= 1000),
    first_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    closed_at timestamptz,
    CHECK ((state = 'open') = (closed_at IS NULL))
);
CREATE TABLE quant_app.brain_nights (
    night date NOT NULL,
    part text NOT NULL CHECK (part IN ('health','ideas','builder')),
    said jsonb NOT NULL CHECK (jsonb_typeof(said) = 'object' AND length(said::text) <= 20000),
    stored_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (night, part)
);
ALTER TABLE quant_app.brain_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE quant_app.brain_nights ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON quant_app.brain_items,quant_app.brain_nights FROM PUBLIC,anon,authenticated,service_role,quant_app_runtime;
GRANT SELECT ON quant_app.brain_items,quant_app.brain_nights TO quant_app_runtime;
GRANT INSERT (item,kind,words) ON quant_app.brain_items TO quant_app_runtime;
GRANT INSERT (night,part,said) ON quant_app.brain_nights TO quant_app_runtime;
GRANT UPDATE (words,state,last_seen,closed_at) ON quant_app.brain_items TO quant_app_runtime;
CREATE POLICY brain_items_read ON quant_app.brain_items FOR SELECT TO quant_app_runtime USING (true);
CREATE POLICY brain_items_add ON quant_app.brain_items FOR INSERT TO quant_app_runtime WITH CHECK (true);
CREATE POLICY brain_items_change ON quant_app.brain_items FOR UPDATE TO quant_app_runtime USING (true) WITH CHECK (true);
CREATE POLICY brain_nights_read ON quant_app.brain_nights FOR SELECT TO quant_app_runtime USING (true);
CREATE POLICY brain_nights_add ON quant_app.brain_nights FOR INSERT TO quant_app_runtime WITH CHECK (true);
COMMIT;
