-- Paper Desk v5: backup clock.
-- GitHub's own scheduler isn't starting runs for this repo, so Supabase's free
-- scheduler (pg_cron) sends GitHub the "go" signal at each scheduled time,
-- the same way the Approve and "Run missing agents now" buttons do.
--
-- Before running: Database > Extensions, turn on pg_cron and pg_net.
-- Paste into SQL Editor and click Run. Safe to re-run.
-- At the end it shows a secret; copy it into Edge Functions > Secrets as CRON_SECRET.

create extension if not exists pg_cron;
create extension if not exists pg_net;

-- 1. A random secret so only this clock can use the "tick" action (created once).
do $$
begin
  if not exists (select 1 from vault.secrets where name = 'desk_cron_secret') then
    perform vault.create_secret(replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''),
                                'desk_cron_secret', 'Paper Desk backup clock');
  end if;
end $$;

-- 2. What the clock does each time: call the decide function with the secret.
create or replace function public.desk_tick(evt text) returns void
language plpgsql security definer set search_path = public as $$
declare s text;
begin
  select decrypted_secret into s from vault.decrypted_secrets where name = 'desk_cron_secret';
  perform net.http_post(
    url     := 'https://gmclthmvtzqpynlwaxeq.supabase.co/functions/v1/decide',
    headers := jsonb_build_object('Content-Type', 'application/json', 'x-cron-secret', s),
    body    := jsonb_build_object('action', 'tick', 'event', evt)
  );
end;
$$;
revoke all on function public.desk_tick(text) from public, anon, authenticated;

-- 3. The schedule (UTC, Monday to Friday), the same times as the GitHub workflows.
select cron.unschedule(jobid) from cron.job where jobname like 'desk-%';
select cron.schedule('desk-tokyo',     '13 7 * * 1-5',  $$select public.desk_tick('catch_up')$$);
select cron.schedule('desk-hong-kong', '43 8 * * 1-5',  $$select public.desk_tick('catch_up')$$);
select cron.schedule('desk-london',    '53 16 * * 1-5', $$select public.desk_tick('catch_up')$$);
select cron.schedule('desk-frankfurt', '7 17 * * 1-5',  $$select public.desk_tick('catch_up')$$);
select cron.schedule('desk-new-york',  '23 21 * * 1-5', $$select public.desk_tick('catch_up')$$);
select cron.schedule('desk-toronto',   '37 21 * * 1-5', $$select public.desk_tick('catch_up')$$);
select cron.schedule('desk-daily',     '17 22 * * 1-5', $$select public.desk_tick('daily')$$);

-- 4. Show the scheduled jobs, and the secret to copy into the function secrets as CRON_SECRET.
select jobname, schedule from cron.job where jobname like 'desk-%' order by jobname;
select decrypted_secret as copy_this_into_CRON_SECRET
from vault.decrypted_secrets where name = 'desk_cron_secret';
