-- Paper Desk v2: private desks for approved members.
-- Paste into Supabase SQL Editor (paper-desk project) and click Run.
-- Safe to run more than once.
--
-- How access works:
--   * The FIRST person who ever signed in becomes the admin (approved).
--   * Everyone after that starts as "pending" and sees nothing until the
--     admin approves them on the website.
--   * Each member can only read their own account, orders and log.
--   * Only the desk (GitHub, secret key) and the edge function write data.

-- ---------------------------------------------------------------- members
create table if not exists public.members (
  user_id      uuid primary key references auth.users(id) on delete cascade,
  email        text not null,
  name         text,
  role         text not null default 'member' check (role in ('admin', 'member')),
  status       text not null default 'pending' check (status in ('pending', 'approved', 'blocked')),
  start_cash   numeric not null default 1000 check (start_cash > 0),
  requested_at timestamptz not null default now(),
  approved_at  timestamptz
);

-- Helper checks used by the security rules. "security definer" lets them
-- read members without tripping over members' own rules.
create or replace function public.is_admin() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.members
                 where user_id = auth.uid() and role = 'admin' and status = 'approved');
$$;

create or replace function public.is_approved() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.members
                 where user_id = auth.uid() and status = 'approved');
$$;

-- Every new sign-in gets a members row. The very first one is the admin.
create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
declare first_user boolean;
begin
  select not exists (select 1 from public.members) into first_user;
  insert into public.members (user_id, email, name, role, status, approved_at)
  values (new.id, coalesce(new.email, ''),
          coalesce(new.raw_user_meta_data->>'full_name', new.raw_user_meta_data->>'name'),
          case when first_user then 'admin' else 'member' end,
          case when first_user then 'approved' else 'pending' end,
          case when first_user then now() end)
  on conflict (user_id) do nothing;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- People who signed in before this script existed: the earliest one is the admin.
insert into public.members (user_id, email, role, status, approved_at)
select id, coalesce(email, ''),
       case when rn = 1 and not exists (select 1 from public.members) then 'admin' else 'member' end,
       case when rn = 1 and not exists (select 1 from public.members) then 'approved' else 'pending' end,
       case when rn = 1 and not exists (select 1 from public.members) then now() end
from (select id, email, row_number() over (order by created_at) as rn from auth.users) u
on conflict (user_id) do nothing;

-- ---------------------------------------------------------------- private desk data
create table if not exists public.accounts (
  user_id    uuid primary key references public.members(user_id) on delete cascade,
  data       jsonb not null,
  updated_at timestamptz not null default now()
);

create table if not exists public.orders (
  user_id     uuid not null references public.members(user_id) on delete cascade,
  order_id    integer not null,
  ticker      text not null,
  city        text not null,
  side        text not null check (side in ('Buy', 'Sell')),
  amount_usd  numeric not null,
  reason      text,
  created     date not null,
  status      text not null default 'pending',
  resolved_at timestamptz,
  primary key (user_id, order_id)
);

create table if not exists public.ledger (
  id         bigint generated always as identity primary key,
  user_id    uuid not null references public.members(user_id) on delete cascade,
  order_id   integer,
  time       timestamptz not null,
  ticker     text,
  city       text,
  side       text,
  amount_usd numeric,
  status     text,
  reason     text
);
create index if not exists ledger_user_time on public.ledger (user_id, time desc);

-- decisions (from v1) stays: one row per Approve / Decline click.
create table if not exists public.decisions (
  id           bigint generated always as identity primary key,
  order_id     integer not null check (order_id > 0),
  decision     text    not null check (decision in ('approve', 'decline')),
  decided_by   uuid,
  decided_at   timestamptz not null default now(),
  processed_at timestamptz
);

-- ---------------------------------------------------------------- security rules
alter table public.members   enable row level security;
alter table public.accounts  enable row level security;
alter table public.orders    enable row level security;
alter table public.ledger    enable row level security;
alter table public.decisions enable row level security;

drop policy if exists "see own row, admin sees all" on public.members;
create policy "see own row, admin sees all" on public.members
  for select to authenticated using (user_id = auth.uid() or public.is_admin());

drop policy if exists "admin manages members" on public.members;
create policy "admin manages members" on public.members
  for update to authenticated using (public.is_admin()) with check (public.is_admin());

drop policy if exists "own account" on public.accounts;
create policy "own account" on public.accounts
  for select to authenticated using (user_id = auth.uid() and public.is_approved());

drop policy if exists "own orders" on public.orders;
create policy "own orders" on public.orders
  for select to authenticated using (user_id = auth.uid() and public.is_approved());

drop policy if exists "own log" on public.ledger;
create policy "own log" on public.ledger
  for select to authenticated using (user_id = auth.uid() and public.is_approved());

-- decisions: no policies, so signed-in users can't read or write it directly.

-- ---------------------------------------------------------------- permissions
revoke all on public.members, public.accounts, public.orders, public.ledger, public.decisions from anon;
revoke all on public.decisions from authenticated;
grant usage on schema public to authenticated, service_role;
grant select on public.members, public.accounts, public.orders, public.ledger to authenticated;
grant update (status, role, start_cash, approved_at) on public.members to authenticated;
grant execute on function public.is_admin(), public.is_approved() to authenticated;
grant all on public.members, public.accounts, public.orders, public.ledger, public.decisions to service_role;
grant usage, select on all sequences in schema public to service_role;
