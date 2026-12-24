-- Applied 24 Dec 2026 with the owner's approval (migration candle_relay). See candle_relay.py.
-- One provider, one endpoint: a stock's days or minutes, or an index's days (index minutes stay sealed). No token, nothing stored.
-- Undo: DROP FUNCTION quant_app.read_candles(text); DROP EXTENSION http;
CREATE EXTENSION IF NOT EXISTS http WITH SCHEMA extensions;
CREATE OR REPLACE FUNCTION quant_app.read_candles(p_path text, OUT status integer, OUT content text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
  IF p_path IS NULL OR length(p_path) > 200 OR p_path !~ '^((NSE_EQ%7CIN[A-Z0-9]{10}/(days|minutes)/1|NSE_INDEX%7C[A-Za-z0-9%]{2,40}/days/1)/[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]{4}-[0-9]{2}-[0-9]{2}|intraday/NSE_EQ%7CIN[A-Z0-9]{10}/minutes/1)$' THEN
    RAISE EXCEPTION 'not a candle request' USING ERRCODE = '22023';
  END IF;
  PERFORM extensions.http_set_curlopt('CURLOPT_TIMEOUT_MS', '15000');
  SELECT r.status, r.content INTO status, content
    FROM extensions.http_get('https://api.upstox.com/v3/historical-candle/' || p_path) AS r;
END $$;
REVOKE ALL ON FUNCTION quant_app.read_candles(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION quant_app.read_candles(text) TO quant_app_runtime;
-- the extension's own functions could call any address: nobody but the owner may use them
DO $$ DECLARE f regprocedure; BEGIN
  FOR f IN SELECT p.oid::regprocedure FROM pg_proc p JOIN pg_depend d ON d.objid = p.oid AND d.classid = 'pg_proc'::regclass AND d.deptype = 'e'
           JOIN pg_extension e ON e.oid = d.refobjid WHERE e.extname = 'http' LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC, anon, authenticated, service_role', f);
  END LOOP; END $$;
