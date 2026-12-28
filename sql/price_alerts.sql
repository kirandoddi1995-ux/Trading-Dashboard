-- Prices the owner wants to be told about on his phone. Same owner rule as equity_operations.watchlist; the watching job has no owner, so it goes through two narrow functions.
BEGIN;
CREATE TABLE equity_operations.price_alerts (
    alert_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id text NOT NULL CHECK (owner_id ~ '^[0-9a-f]{64}$'),
    ticker text NOT NULL CHECK (ticker ~ '^[A-Z0-9&.\-]{1,32}$'),
    above boolean NOT NULL,
    level numeric(14,2) NOT NULL CHECK (level > 0),
    made_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    told_at timestamptz,
    told_price numeric(14,2),
    CHECK ((told_at IS NULL) = (told_price IS NULL))
);
CREATE UNIQUE INDEX price_alerts_waiting ON equity_operations.price_alerts (owner_id, ticker, above, level) WHERE told_at IS NULL;
ALTER TABLE equity_operations.price_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.price_alerts FORCE ROW LEVEL SECURITY;
REVOKE ALL ON equity_operations.price_alerts FROM PUBLIC,anon,authenticated,service_role,equity_research_collector,quant_app_runtime;
GRANT SELECT,INSERT,DELETE ON equity_operations.price_alerts TO quant_app_runtime;
CREATE POLICY price_alerts_owner_read ON equity_operations.price_alerts FOR SELECT TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
CREATE POLICY price_alerts_owner_add ON equity_operations.price_alerts FOR INSERT TO quant_app_runtime
    WITH CHECK (owner_id = current_setting('app.position_owner',true) AND told_at IS NULL);
CREATE POLICY price_alerts_owner_remove ON equity_operations.price_alerts FOR DELETE TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));

CREATE FUNCTION equity_operations.price_alerts_open() RETURNS TABLE (alert_id uuid, ticker text, above boolean, level double precision)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS
$$ SELECT a.alert_id, a.ticker, a.above, a.level::float8 FROM equity_operations.price_alerts a WHERE a.told_at IS NULL ORDER BY a.made_at LIMIT 500 $$;
CREATE FUNCTION equity_operations.price_alert_told(wanted uuid, price double precision) RETURNS boolean
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = '' AS
$$ WITH done AS (UPDATE equity_operations.price_alerts a SET told_at = clock_timestamp(), told_price = round(price::numeric, 2) WHERE a.alert_id = wanted AND a.told_at IS NULL AND price > 0 RETURNING 1) SELECT EXISTS (SELECT 1 FROM done) $$;
REVOKE ALL ON FUNCTION equity_operations.price_alerts_open(), equity_operations.price_alert_told(uuid, double precision) FROM PUBLIC,anon,authenticated,service_role,equity_research_collector;
GRANT EXECUTE ON FUNCTION equity_operations.price_alerts_open(), equity_operations.price_alert_told(uuid, double precision) TO quant_app_runtime;
COMMIT;
