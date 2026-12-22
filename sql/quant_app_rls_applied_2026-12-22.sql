-- APPLIED to the live project on 22 Dec 2026 (record only; not run by any workflow).
-- Row level security for the 14 quant_app tables that still had it off. The policies repeat exactly the
-- grants each role already held, so nothing the collectors do changes. anon / authenticated get no policy.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['feature_observations','collector_leases','evidence_ledger_events','mf_disclosures','schema_migrations','corporate_actions','runtime_attestations','validation_runs','instrument_enrichment_checks','resilience_state_events','data_quality_events','recovery_drills','collection_runs','execution_surveillance_events'] LOOP
    EXECUTE format('ALTER TABLE quant_app.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY %I ON quant_app.%I FOR SELECT TO quant_app_runtime USING (true)', t||'_rt_select', t);
    EXECUTE format('CREATE POLICY %I ON quant_app.%I FOR INSERT TO quant_app_runtime WITH CHECK (true)', t||'_rt_insert', t);
    IF t NOT IN ('evidence_ledger_events','resilience_state_events') THEN   -- append-only: no UPDATE grant
      EXECUTE format('CREATE POLICY %I ON quant_app.%I FOR UPDATE TO quant_app_runtime USING (true) WITH CHECK (true)', t||'_rt_update', t);
    END IF;
  END LOOP;
  CREATE POLICY evidence_ledger_events_archive_select ON quant_app.evidence_ledger_events FOR SELECT TO quant_archive_worker USING (true);
END $$;
-- Undo for one table: ALTER TABLE quant_app.<table> DISABLE ROW LEVEL SECURITY;
