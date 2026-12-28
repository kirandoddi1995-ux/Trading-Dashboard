-- On-time market-data loads: Supabase Cron -> dispatch-scheduled-collector Edge Function ->
-- GitHub workflow_dispatch of intraday-ltp.yml (every 5 minutes, 09:15-15:30 IST), intraday-list.yml
-- (10:01 IST; it refuses quotes read after 10:15), shortlist-alerts.yml (09:20, 09:25, then every
-- 15 minutes to 14:15 IST; one run watches until 15:00, the next stands by), price-alerts.yml (every
-- 15 minutes from 08:40 to 15:25 IST; the owner's own price alerts until 15:30), live-paper.yml (09:05, 09:20, then every 15 minutes to
-- 14:20 IST; one run trades on paper until 15:10, the next stands by) and
-- exchange-daily.yml (07:17 IST, for the F&O ban list in force that day, which NSE posts the evening
-- before under the next day's date; 19:13 and 21:17 IST). GitHub starts this repository's own schedules 1-8 h
-- late, so a 5-minute price snapshot could never run on them. The workflows skip NSE holidays or
-- are insert-only, so an extra start costs seconds and writes nothing twice.
--
-- Prerequisites: the same ones as supabase/archive-nightly-cron.sql, and the Edge Function
-- redeployed with the intraday-ltp / intraday-list / shortlist-alerts / price-alerts / live-paper / exchange-daily targets.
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
where jobname in ('intraday-ltp-open-ist', 'intraday-ltp-day-ist', 'intraday-ltp-close-ist', 'intraday-list-1001-ist', 'shortlist-alerts-ist', 'shortlist-alerts-day-ist', 'price-alerts-ist', 'live-paper-open-ist', 'live-paper-day-ist', 'exchange-daily-0717-ist', 'exchange-daily-1913-ist', 'exchange-daily-2117-ist');

select cron.schedule(
  'intraday-ltp-open-ist',
  '45-55/5 3 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"intraday-ltp","schedule":"09:15-09:25 IST Monday-Friday, every 5 min"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'intraday-ltp-day-ist',
  '*/5 4-9 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"intraday-ltp","schedule":"09:30-15:25 IST Monday-Friday, every 5 min"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'intraday-ltp-close-ist',
  '0 10 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"intraday-ltp","schedule":"15:30 IST Monday-Friday"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'intraday-list-1001-ist',
  '31 4 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"intraday-list","schedule":"10:01 IST Monday-Friday"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'price-alerts-ist',
  '10-55/15 3-9 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"price-alerts","schedule":"08:40-15:25 IST Monday-Friday, every 15 min (one run watches, the next stands by)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'live-paper-open-ist',
  '35,50 3 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"live-paper","schedule":"09:05 and 09:20 IST Monday-Friday (one run trades on paper, the next stands by)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'live-paper-day-ist',
  '5-50/15 4-8 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"live-paper","schedule":"09:35-14:20 IST Monday-Friday, every 15 min (stand-by for the live paper trades)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'shortlist-alerts-ist',
  '50,55 3 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"shortlist-alerts","schedule":"09:20 and 09:25 IST Monday-Friday (one run watches, the next stands by)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'shortlist-alerts-day-ist',
  '*/15 4-8 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"shortlist-alerts","schedule":"09:30-14:15 IST Monday-Friday, every 15 min (stand-by for the alerts)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'exchange-daily-0717-ist',
  '47 1 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"exchange-daily","schedule":"07:17 IST Monday-Friday (the ban list of the day)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'exchange-daily-1913-ist',
  '43 13 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"exchange-daily","schedule":"19:13 IST Monday-Friday"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

select cron.schedule(
  'exchange-daily-2117-ist',
  '47 15 * * 1-5',
  $job$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_project_url') || '/functions/v1/dispatch-scheduled-collector',
      headers := jsonb_build_object(
        'content-type', 'application/json',
        'x-dispatch-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'collector_dispatch_shared_secret')
      ),
      body := '{"target":"exchange-daily","schedule":"21:17 IST Monday-Friday (repairs a late file)"}'::jsonb,
      timeout_milliseconds := 10000
    );
  $job$
);

-- Installation check: twelve rows, active, with these schedules.
select jobid, jobname, schedule, active
from cron.job
where jobname like 'intraday-l%-ist' or jobname like 'exchange-daily-%-ist' or jobname like 'shortlist-alerts%-ist' or jobname like 'live-paper-%-ist' or jobname = 'price-alerts-ist'
order by jobname;

-- Undo (stops the price snapshots, the ten o'clock list, both kinds of alerts and the live paper trades; exchange-daily keeps its late GitHub schedule):
--   select cron.unschedule(jobid) from cron.job where jobname like 'intraday-l%-ist' or jobname like 'exchange-daily-%-ist' or jobname like 'shortlist-alerts%-ist' or jobname like 'live-paper-%-ist' or jobname = 'price-alerts-ist';
