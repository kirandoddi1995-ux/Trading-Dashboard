-- On-time research-only NIFTY option snapshots: Supabase Cron -> dispatch-scheduled-collector
-- Edge Function -> GitHub workflow_dispatch option-research-capture.yml (on_time_cron input).
-- GitHub delivered this workflow's own schedule 1-8 h late (Dec 2026), always past the
-- ten-minute capture window, so no slot was ever captured on schedule. Each job fires five
-- minutes before its slot; the job waits in Python until the slot. The workflow still
-- needs OPTION_CAPTURE_ENABLED = true: with it off the dispatched run is skipped (no alert).
--
-- Prerequisites: the same ones as supabase/archive-nightly-cron.sql, and the Edge
-- Function redeployed with the option-capture-1015 / -1145 / -1345 / -1500 / -audit targets.
-- Contains secret NAMES only. Safe to re-run. Undo: see the last comment.

-- 0. Pre-check before any change: both Vault secrets the jobs read must exist.
do $precheck$
begin
  if (select count(*) from vault.decrypted_secrets
      where name in ('collector_dispatch_project_url', 'collector_dispatch_shared_secret')
        and coalesce(decrypted_secret, '') <> '') <> 2 then
    raise exception 'collector_dispatch_* Vault secrets missing: nothing changed';
  end if;
end
$precheck$;

select cron.unschedule(jobid)
from cron.job
where jobname in ('option-capture-1015-ist', 'option-capture-1145-ist', 'option-capture-1345-ist', 'option-capture-1500-ist', 'option-capture-audit-ist');

select cron.schedule(
  'option-capture-1015-ist',
  '40 4 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"option-capture-1015","schedule":"10:10 IST Monday-Friday (10:15 slot)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'option-capture-1145-ist',
  '10 6 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"option-capture-1145","schedule":"11:40 IST Monday-Friday (11:45 slot)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'option-capture-1345-ist',
  '10 8 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"option-capture-1345","schedule":"13:40 IST Monday-Friday (13:45 slot)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'option-capture-1500-ist',
  '25 9 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"option-capture-1500","schedule":"14:55 IST Monday-Friday (15:00 slot)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'option-capture-audit-ist',
  '30 11 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"option-capture-audit","schedule":"17:00 IST Monday-Friday (audit)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

-- Installation check: five rows, active, with these schedules.
select jobid, jobname, schedule, active
from cron.job
where jobname like 'option-capture-%-ist'
order by jobname;

-- Undo (stops on-time starts; the workflow keeps only its late GitHub audit):
--   select cron.unschedule(jobid) from cron.job where jobname like 'option-capture-%-ist';
