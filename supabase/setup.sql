-- Paper Desk: Supabase setup. Paste into SQL Editor and click Run.
-- Creates one table that stores your Approve / Decline clicks.

create table if not exists public.decisions (
  id           bigint generated always as identity primary key,
  order_id     integer not null check (order_id > 0),
  decision     text    not null check (decision in ('approve', 'decline')),
  decided_by   uuid,
  decided_at   timestamptz not null default now(),
  processed_at timestamptz            -- filled in by the desk once handled
);

-- Lock the table down. With row level security on and no policies,
-- the public website key can't read or write it at all.
-- Only the edge function and the desk (using the secret key) can.
alter table public.decisions enable row level security;
revoke all on public.decisions from anon, authenticated;

create index if not exists decisions_unprocessed
  on public.decisions (processed_at) where processed_at is null;
