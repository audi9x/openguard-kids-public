-- Free-tier application login protection. Password verification remains in Auth;
-- only the Edge service can acquire/complete a fenced account attempt.
create table ogk_private.login_attempts (
  account_hash text primary key check (account_hash ~ '^[a-f0-9]{64}$'),
  failures smallint not null default 0 check (failures between 0 and 5),
  locked_until timestamptz,
  attempt_id uuid,
  attempt_until timestamptz,
  updated_at timestamptz not null default now()
);
alter table ogk_private.login_attempts enable row level security;
revoke all on ogk_private.login_attempts from public, anon, authenticated;
create index login_attempts_retention on ogk_private.login_attempts(updated_at);

create function ogk_private.login_lock_seconds() returns integer
language sql stable set search_path = '' as $$
  -- Production has no short-duration configuration or environment switch.
  select 900
$$;
revoke all on function ogk_private.login_lock_seconds() from public, anon, authenticated;

create function public.ogk_login_begin(p_key text) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  attempt ogk_private.login_attempts;
  checked_at timestamptz;
  lease uuid := gen_random_uuid();
begin
  if p_key is null or p_key !~ '^[a-f0-9]{64}$' then raise exception 'invalid_login_key'; end if;
  insert into ogk_private.login_attempts(account_hash) values(p_key) on conflict do nothing;
  select * into attempt from ogk_private.login_attempts where account_hash = p_key for update;
  checked_at := clock_timestamp();
  if attempt.locked_until > checked_at then
    return jsonb_build_object('status','locked','retry_after_seconds',greatest(1,ceil(extract(epoch from attempt.locked_until-checked_at))::integer));
  end if;
  if attempt.attempt_until > checked_at then
    return jsonb_build_object('status','busy','retry_after_seconds',1);
  end if;
  update ogk_private.login_attempts set
    failures = case when locked_until is not null then 0 else failures end,
    locked_until = null, attempt_id = lease,
    attempt_until = checked_at + interval '30 seconds', updated_at = checked_at
  where account_hash = p_key;
  return jsonb_build_object('status','allowed','lease',lease);
end $$;

create function public.ogk_login_finish(p_key text,p_lease uuid,p_outcome text) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  attempt ogk_private.login_attempts;
  checked_at timestamptz;
  next_failures integer;
  duration integer;
begin
  if p_outcome is null or p_outcome not in ('success','failure','cancel') then raise exception 'invalid_login_outcome'; end if;
  select * into attempt from ogk_private.login_attempts where account_hash = p_key for update;
  checked_at := clock_timestamp();
  if not found or p_lease is null or attempt.attempt_id is null or attempt.attempt_until is null
    or attempt.attempt_id is distinct from p_lease or attempt.attempt_until <= checked_at then
    return jsonb_build_object('status','stale','accepted',false,'retry_after_seconds',1);
  end if;
  next_failures := case p_outcome when 'success' then 0 when 'failure' then least(5,attempt.failures+1) else attempt.failures end;
  duration := ogk_private.login_lock_seconds();
  update ogk_private.login_attempts set failures = next_failures,
    locked_until = case when next_failures >= 5 then checked_at + make_interval(secs => duration) else null end,
    attempt_id = null, attempt_until = null, updated_at = checked_at
  where account_hash = p_key;
  if next_failures >= 5 then
    return jsonb_build_object('status','locked','accepted',true,'retry_after_seconds',duration);
  end if;
  return jsonb_build_object('status','ok','accepted',true);
end $$;

revoke all on function public.ogk_login_begin(text),public.ogk_login_finish(text,uuid,text) from public,anon,authenticated;
grant execute on function public.ogk_login_begin(text),public.ogk_login_finish(text,uuid,text) to service_role;

comment on table ogk_private.login_attempts is 'Application lockout: keyed hash only, no email/password/IP; authoritative 5-failure state and fenced verification lease.';

-- Reuse the existing scheduled retention job; no new service or scheduler.
create or replace function public.ogk_retention() returns void language plpgsql security definer set search_path='' as $$
begin
  delete from public.events where ts<now()-interval '90 days';
  delete from public.event_batches where received_at<now()-interval '90 days';
  delete from public.requests where created_at<now()-interval '90 days' and status<>'pending';
  delete from public.audit_log where at<now()-interval '90 days';
  delete from public.commands where created_at<now()-interval '90 days';
  delete from public.browser_sessions where expires_at<now();
  delete from public.enrollment_codes where expires_at<now()-interval '1 day';
  delete from public.api_rate_limits where window_start<now()-interval '1 day';
  delete from ogk_private.login_attempts where updated_at<now()-interval '90 days';
end $$;
