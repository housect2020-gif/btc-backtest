-- Paper Desk v4: trading style, auto sells, pause buttons, global stop, desk reset, $10,000 default.
-- Run AFTER setup_v2.sql and setup_v3_settings.sql. Paste into SQL Editor and click Run. Safe to re-run.

-- Personal settings: sell automatically, pause my desk (and why it was paused).
alter table public.settings add column if not exists auto_sells    boolean not null default true;
alter table public.settings add column if not exists paused        boolean not null default false;
alter table public.settings add column if not exists paused_reason text;
alter table public.settings add column if not exists style text not null default 'balanced';
alter table public.settings drop constraint if exists settings_style_check;
alter table public.settings add constraint settings_style_check check (style in ('focused', 'balanced', 'broad'));

-- Admin can ask the desk to wipe and restart a member's desk with their starting cash.
alter table public.members add column if not exists reset_requested boolean not null default false;
alter table public.members alter column start_cash set default 10000;
grant update (status, role, start_cash, approved_at, reset_requested) on public.members to authenticated;

-- One switch that stops every desk (admin only).
create table if not exists public.control (
  id         integer primary key default 1 check (id = 1),
  all_paused boolean not null default false,
  updated_at timestamptz not null default now()
);
insert into public.control (id) values (1) on conflict (id) do nothing;

alter table public.control enable row level security;
drop policy if exists "members read control" on public.control;
create policy "members read control" on public.control
  for select to authenticated using (public.is_approved());
drop policy if exists "admin changes control" on public.control;
create policy "admin changes control" on public.control
  for update to authenticated using (public.is_admin()) with check (public.is_admin());

revoke all on public.control from anon;
grant select on public.control to authenticated;
grant update (all_paused, updated_at) on public.control to authenticated;
grant all on public.control to service_role;
