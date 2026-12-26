-- Storage retention, approved by Kiran on 24 Dec 2026. Matches the predicates in archive_maintenance.py (tested).
-- 1. Daily stock lists: a row older than 14 days may go once no stored scan row of that day AND that stock
--    remains. Before, one kept scan row held the whole day's list (about 2,780 rows) for ever.
-- 2. Evidence ledger: a one-event record older than 60 days may go, but nothing from the day before the
--    oldest stored scan day onwards. Only the archive role, and only through this guard; updates stay refused.
-- The archive job copies every row to Drive and checks the copy before it deletes. Transactional, rerunnable.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

CREATE OR REPLACE FUNCTION quant_app.guard_canonical_archive_delete() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog' AS $function$
DECLARE cutoff date := (statement_timestamp() AT TIME ZONE 'UTC')::date - 14;
BEGIN
    IF current_user <> 'quant_archive_worker' THEN RETURN OLD; END IF;
    PERFORM quant_app.lock_canonical_archive_dependencies();
    IF NOT (OLD.snapshot_date < cutoff
        AND OLD.observed_at < (cutoff::timestamp AT TIME ZONE 'UTC')
        AND EXISTS (SELECT 1 FROM quant_app.universe_snapshots h
            WHERE h.snapshot_date=OLD.snapshot_date
              AND h.observed_at < (cutoff::timestamp AT TIME ZONE 'UTC'))
        AND OLD.snapshot_date < (SELECT max(snapshot_date) FROM quant_app.universe_snapshots)
        AND OLD.snapshot_date < (SELECT max(snapshot_date) FROM quant_app.universe_snapshots WHERE is_complete)
        AND NOT EXISTS (SELECT 1 FROM quant_app.scanner_observations o
            WHERE o.universe_snapshot_date=OLD.snapshot_date
              AND o.instrument_key=OLD.instrument_key)) IS TRUE THEN
        RAISE EXCEPTION 'Canonical snapshot is protected by age or reader dependencies';
    END IF;
    RETURN OLD;
END $function$;

CREATE OR REPLACE FUNCTION quant_app.guard_ledger_archive_delete() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog' AS $function$
DECLARE cutoff date := (statement_timestamp() AT TIME ZONE 'UTC')::date - 60;
BEGIN
    IF current_user <> 'quant_archive_worker' THEN
        RAISE EXCEPTION 'evidence ledger events are immutable';
    END IF;
    IF (OLD.recorded_at < (cutoff::timestamp AT TIME ZONE 'UTC')
        AND OLD.recorded_at < (((SELECT min(as_of_date) FROM quant_app.scanner_observations) - 1)::timestamp
                               AT TIME ZONE 'UTC')
        AND OLD.event_type IN ('DECISION_BATCH_EVALUATED','DECISION_EVALUATED','RISK_DECISION',
                               'CONTINUOUS_DECISION','SIGNAL_CREATED')
        AND NOT EXISTS (SELECT 1 FROM quant_app.evidence_ledger_events x
            WHERE x.aggregate_id=OLD.aggregate_id AND x.event_id<>OLD.event_id)) IS NOT TRUE THEN
        RAISE EXCEPTION 'Ledger event is protected by age, type or a stored scan';
    END IF;
    RETURN OLD;
END $function$;

DROP TRIGGER IF EXISTS evidence_ledger_no_delete ON quant_app.evidence_ledger_events;
CREATE TRIGGER evidence_ledger_no_delete BEFORE DELETE ON quant_app.evidence_ledger_events
    FOR EACH ROW EXECUTE FUNCTION quant_app.guard_ledger_archive_delete();

GRANT DELETE ON quant_app.evidence_ledger_events TO quant_archive_worker;
DROP POLICY IF EXISTS evidence_ledger_events_archive_delete ON quant_app.evidence_ledger_events;
CREATE POLICY evidence_ledger_events_archive_delete ON quant_app.evidence_ledger_events
    FOR DELETE TO quant_archive_worker USING (true);
COMMIT;
