create schema if not exists ogk_private;
revoke all on schema ogk_private from public, anon, authenticated;
create extension if not exists pgcrypto with schema extensions;
create extension if not exists pg_cron;

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  name_cipher text not null,
  role text not null default 'parent' check (role in ('parent','admin')),
  created_at timestamptz not null default now()
);
create table public.children (
  id uuid primary key default gen_random_uuid(),
  parent_id uuid not null references public.profiles(id) on delete cascade,
  name_cipher text not null,
  age smallint not null check (age between 3 and 18),
  creation_digest text,
  purge_generation integer not null default 0,
  deleted_at timestamptz,
  created_at timestamptz not null default now()
);
create index children_owner on public.children(parent_id);
create table public.devices (
  id uuid primary key default gen_random_uuid(),
  child_id uuid not null references public.children(id) on delete cascade,
  auth_user_id uuid unique references auth.users(id) on delete set null,
  name_cipher text not null,
  fingerprint_hash text not null,
  purge_token_hash text,
  last_seen timestamptz,
  used_seconds integer not null default 0 check (used_seconds >= 0),
  effective_limit_seconds integer check (effective_limit_seconds >= 0),
  usage_date date,
  policy_version integer not null default 0,
  desired_locked boolean not null default false,
  locked boolean not null default false,
  revoked_at timestamptz,
  purge_acked_generation integer not null default 0,
  created_at timestamptz not null default now()
);
create index devices_child on public.devices(child_id);
create table public.enrollment_codes (
  code_hash text primary key,
  child_id uuid not null references public.children(id) on delete cascade,
  device_name_cipher text not null,
  expires_at timestamptz not null,
  used_at timestamptz,
  device_id uuid references public.devices(id) on delete set null,
  provision_lease uuid,
  provision_until timestamptz,
  receipt_cipher text,
  created_at timestamptz not null default now()
);
create table public.policies (
  id uuid primary key,
  child_id uuid not null references public.children(id) on delete cascade,
  version integer not null check (version > 0),
  document jsonb not null check (jsonb_typeof(document) = 'object'),
  payload text not null,
  signature text not null,
  public_key text not null,
  created_at timestamptz not null default now(),
  unique(child_id,version)
);
create index policies_latest on public.policies(child_id,version desc);
create table public.requests (
  id uuid primary key default gen_random_uuid(),
  child_id uuid not null references public.children(id) on delete cascade,
  device_id uuid not null references public.devices(id) on delete cascade,
  kind text not null check (kind in ('time','app','website')),
  minutes smallint check (minutes in (15,30)),
  app_id text,
  website text,
  note_cipher text,
  status text not null default 'pending' check (status in ('pending','approved','rejected')),
  decided_by uuid references public.profiles(id),
  created_at timestamptz not null default now(),
  decided_at timestamptz,
  check ((kind='time' and minutes is not null) or (kind='app' and app_id is not null) or (kind='website' and website is not null))
);
create index requests_child on public.requests(child_id,created_at desc);
create table public.commands (
  id uuid primary key default gen_random_uuid(),
  device_id uuid not null references public.devices(id) on delete cascade,
  kind text not null check (kind in ('lock','unlock','grant_time','purge')),
  payload jsonb not null default '{}',
  status text not null default 'pending' check (status in ('pending','received','executed','failed')),
  idempotency_key uuid not null unique,
  issued_by uuid references public.profiles(id),
  created_at timestamptz not null default now(),
  expires_at timestamptz not null default (now()+interval '5 minutes'),
  received_at timestamptz,
  executed_at timestamptz,
  result text
);
create index commands_outstanding on public.commands(device_id,status,created_at);
create table public.events (
  ts timestamptz not null,
  device_id uuid not null references public.devices(id) on delete cascade,
  child_id uuid not null references public.children(id) on delete cascade,
  type text not null check (type in ('app_start','app_stop','domain_query','blocked_app','blocked_domain','quota_warning','locked','unlock_request','override_granted')),
  subject text not null check (length(subject) between 1 and 253),
  duration_sec integer not null check (duration_sec between 0 and 86400),
  policy_id uuid references public.policies(id) on delete set null
);
create index events_child_time on public.events(child_id,ts desc);
create index events_device_time on public.events(device_id,ts desc);
create table public.event_batches (
  device_id uuid not null references public.devices(id) on delete cascade,
  batch_id uuid not null,
  digest text not null,
  received_at timestamptz not null default now(),
  primary key(device_id,batch_id)
);
create table public.audit_log (
  id uuid primary key default gen_random_uuid(),
  child_id uuid references public.children(id) on delete cascade,
  actor_id uuid not null references public.profiles(id),
  at timestamptz not null default now(),
  ip inet not null,
  action text not null,
  before_value jsonb,
  after_value jsonb,
  revision integer
);
create index audit_child_time on public.audit_log(child_id,at desc);
create table public.browser_sessions (
  token_hash text primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  secret_cipher text not null,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null default (now()+interval '12 hours'),
  refresh_lease uuid,
  refresh_until timestamptz
);
create table ogk_private.password_attempts (
  user_id uuid primary key references auth.users(id) on delete cascade,
  failures integer not null default 0,
  locked_until timestamptz,
  updated_at timestamptz not null default now()
);
create table public.api_rate_limits (
  bucket text not null,
  key_hash text not null,
  window_start timestamptz not null,
  attempts integer not null,
  primary key(bucket,key_hash)
);

-- Public API roles can only read scoped rows. All mutations use the verified
-- Edge facade and tightly granted transaction functions below.
do $$ declare item text; begin
  foreach item in array array['profiles','children','devices','enrollment_codes','policies','requests','commands','events','event_batches','audit_log','browser_sessions','api_rate_limits'] loop
    execute format('alter table public.%I enable row level security',item);
    execute format('revoke all on public.%I from anon, authenticated',item);
    execute format('grant all on public.%I to service_role',item);
  end loop;
end $$;
alter table ogk_private.password_attempts enable row level security;

create function ogk_private.active_identity(parent_session boolean default false) returns boolean language sql stable security definer set search_path='' as $$
  select exists(select 1 from auth.sessions s where s.id=nullif(auth.jwt()->>'session_id','')::uuid and s.user_id=(select auth.uid()) and (not parent_session or s.created_at>now()-interval '12 hours'))
$$;
create function ogk_private.owns_child(target uuid) returns boolean language sql stable security definer set search_path='' as $$
  select ogk_private.active_identity(true) and exists(select 1 from public.children c where c.id=target and c.parent_id=(select auth.uid()))
$$;
create function ogk_private.views_child(target uuid) returns boolean language sql stable security definer set search_path='' as $$
  select ogk_private.owns_child(target) or (ogk_private.active_identity() and exists(select 1 from public.devices d where d.child_id=target and d.auth_user_id=(select auth.uid()) and d.revoked_at is null))
$$;
create function ogk_private.views_device(target uuid) returns boolean language sql stable security definer set search_path='' as $$
  select exists(select 1 from public.devices d where d.id=target and (ogk_private.owns_child(d.child_id) or (ogk_private.active_identity() and d.auth_user_id=(select auth.uid()) and d.revoked_at is null)))
$$;
revoke all on all functions in schema ogk_private from public,anon,authenticated;
grant usage on schema ogk_private to authenticated;
grant execute on function ogk_private.active_identity(boolean),ogk_private.owns_child(uuid),ogk_private.views_child(uuid),ogk_private.views_device(uuid) to authenticated;
grant select on public.profiles,public.children,public.devices,public.policies,public.commands,public.events,public.audit_log to authenticated;
create policy own_profile on public.profiles for select to authenticated using(id=(select auth.uid()) and ogk_private.active_identity(true));
create policy scoped_children on public.children for select to authenticated using(ogk_private.views_child(id));
create policy scoped_devices on public.devices for select to authenticated using(ogk_private.views_device(id));
create policy scoped_policies on public.policies for select to authenticated using(ogk_private.views_child(child_id));
create policy scoped_commands on public.commands for select to authenticated using(ogk_private.views_device(device_id));
create policy scoped_events on public.events for select to authenticated using(ogk_private.views_child(child_id));
create policy scoped_audit on public.audit_log for select to authenticated using(ogk_private.views_child(child_id));

create function public.ogk_password_verification(event jsonb) returns jsonb language plpgsql security definer set search_path='' as $$
declare attempt ogk_private.password_attempts; uid uuid := (event->>'user_id')::uuid; valid boolean := (event->>'valid')::boolean;
begin
  insert into ogk_private.password_attempts(user_id) values(uid) on conflict do nothing;
  select * into attempt from ogk_private.password_attempts where user_id=uid for update;
  if attempt.locked_until > now() then
    return jsonb_build_object('decision','reject','message','Tài khoản tạm khóa 15 phút sau 5 lần đăng nhập sai.','should_logout_user',false);
  end if;
  if valid then
    update ogk_private.password_attempts set failures=0,locked_until=null,updated_at=now() where user_id=uid;
  else
    if attempt.locked_until is not null or attempt.updated_at < now()-interval '15 minutes' then attempt.failures:=0; end if;
    update ogk_private.password_attempts set failures=attempt.failures+1,
      locked_until=case when attempt.failures+1 >= 5 then now()+interval '15 minutes' else null end,updated_at=now() where user_id=uid;
  end if;
  return jsonb_build_object('decision','continue');
end $$;
revoke all on function public.ogk_password_verification(jsonb) from public,anon,authenticated;
grant execute on function public.ogk_password_verification(jsonb) to supabase_auth_admin;

create function public.ogk_rate_limit(p_bucket text,p_key text,p_limit integer,p_seconds integer) returns boolean language plpgsql security definer set search_path='' as $$
declare count integer;
begin
  insert into public.api_rate_limits as limits(bucket,key_hash,window_start,attempts) values(p_bucket,p_key,now(),1)
  on conflict(bucket,key_hash) do update set
    window_start=case when limits.window_start<now()-make_interval(secs=>p_seconds) then now() else limits.window_start end,
    attempts=case when limits.window_start<now()-make_interval(secs=>p_seconds) then 1 else limits.attempts+1 end
  returning attempts into count;
  return count<=p_limit;
end $$;

create function public.ogk_claim_session_refresh(p_hash text,p_lease uuid) returns boolean language plpgsql security definer set search_path='' as $$
begin
  update public.browser_sessions set refresh_lease=p_lease,refresh_until=now()+interval '10 seconds'
  where token_hash=p_hash and expires_at>now() and (refresh_until is null or refresh_until<now());
  return found;
end $$;

create function public.ogk_active_auth_session(p_user uuid,p_session uuid,p_parent boolean) returns boolean language sql stable security definer set search_path='' as $$
  select exists(select 1 from auth.sessions where id=p_session and user_id=p_user and (not p_parent or created_at>now()-interval '12 hours'))
$$;

create function public.ogk_redeem_enrollment(p_hash text,p_fingerprint text,p_name text,p_lease uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare code public.enrollment_codes; device public.devices;
begin
  select * into code from public.enrollment_codes where code_hash=p_hash for update;
  if not found or code.expires_at<=now() then raise exception 'invalid_enrollment'; end if;
  perform 1 from public.children where id=code.child_id and deleted_at is null for update;
  if not found then raise exception 'child_unavailable'; end if;
  if code.device_id is not null then
    select * into device from public.devices where id=code.device_id and fingerprint_hash=p_fingerprint and revoked_at is null for update;
    if not found then raise exception 'invalid_enrollment'; end if;
    if code.receipt_cipher is not null then
      return jsonb_build_object('receipt_cipher',code.receipt_cipher);
    end if;
    if code.provision_until>now() then raise exception 'enrollment_in_progress'; end if;
  else
    insert into public.devices(child_id,name_cipher,fingerprint_hash) values(code.child_id,coalesce(p_name,code.device_name_cipher),p_fingerprint) returning * into device;
  end if;
  update public.enrollment_codes set used_at=coalesce(used_at,now()),device_id=device.id,
    provision_lease=p_lease,provision_until=now()+interval '30 seconds' where code_hash=p_hash;
  return jsonb_build_object('device',to_jsonb(device));
end $$;

create function public.ogk_enrollment_auth_user(p_device uuid) returns uuid language sql stable security definer set search_path='' as $$
  select id from auth.users where email=p_device::text||'@devices.openguard.invalid'
$$;

create function public.ogk_complete_enrollment(p_hash text,p_lease uuid,p_receipt text,p_purge_hash text) returns boolean language plpgsql security definer set search_path='' as $$
declare device_id uuid;
begin
  update public.enrollment_codes set receipt_cipher=p_receipt,provision_lease=null,provision_until=null
  where code_hash=p_hash and provision_lease=p_lease returning enrollment_codes.device_id into device_id;
  if not found then return false; end if;
  update public.devices set purge_token_hash=p_purge_hash where id=device_id;
  return true;
end $$;

create function public.ogk_release_enrollment(p_hash text,p_lease uuid) returns void language sql security definer set search_path='' as $$
  update public.enrollment_codes set provision_lease=null,provision_until=null where code_hash=p_hash and provision_lease=p_lease
$$;

create function public.ogk_save_policy(p_actor uuid,p_child uuid,p_expected integer,p_document jsonb,p_payload text,p_signature text,p_public_key text,p_ip inet) returns public.policies language plpgsql security definer set search_path='' as $$
declare old public.policies; saved_policy public.policies; envelope jsonb := p_payload::jsonb;
begin
  perform 1 from public.children where id=p_child and parent_id=p_actor and deleted_at is null for update;
  if not found then raise exception 'not_found'; end if;
  select * into old from public.policies where child_id=p_child order by version desc limit 1;
  if coalesce(old.version,0)<>p_expected then raise exception 'version_conflict'; end if;
  if old.document is not null and not (p_document->'web'->'schoolDomains' @> old.document->'web'->'schoolDomains') then raise exception 'protected_school_exemption'; end if;
  if (envelope->>'child_id')::uuid<>p_child or (envelope->>'version')::integer<>p_expected+1 or envelope->'document'<>p_document then raise exception 'invalid_policy_envelope'; end if;
  insert into public.policies(id,child_id,version,document,payload,signature,public_key)
  values((envelope->>'policy_id')::uuid,p_child,p_expected+1,p_document,p_payload,p_signature,p_public_key) returning * into saved_policy;
  insert into public.audit_log(child_id,actor_id,ip,action,before_value,after_value,revision)
  values(p_child,p_actor,p_ip,'policy_updated',old.document,p_document,saved_policy.version);
  return saved_policy;
end $$;

create function public.ogk_create_child(p_actor uuid,p_child uuid,p_name text,p_age integer,p_digest text,p_document jsonb,p_payload text,p_signature text,p_public_key text,p_ip inet) returns public.children language plpgsql security definer set search_path='' as $$
declare child public.children;
begin
  perform 1 from public.profiles where id=p_actor for update;
  if not found then raise exception 'not_found'; end if;
  select * into child from public.children where id=p_child;
  if found then
    if child.parent_id<>p_actor or child.creation_digest is distinct from p_digest or child.deleted_at is not null then raise exception 'idempotency_conflict'; end if;
    return child;
  end if;
  insert into public.children(id,parent_id,name_cipher,age,creation_digest)
    values(p_child,p_actor,p_name,p_age,p_digest) returning * into child;
  perform public.ogk_save_policy(p_actor,p_child,0,p_document,p_payload,p_signature,p_public_key,p_ip);
  return child;
end $$;

create function public.ogk_issue_command(p_actor uuid,p_device uuid,p_kind text,p_minutes integer,p_key uuid,p_ip inet) returns public.commands language plpgsql security definer set search_path='' as $$
declare device public.devices; command public.commands;
begin
  select d.* into device from public.devices d join public.children c on c.id=d.child_id where d.id=p_device and c.parent_id=p_actor and c.deleted_at is null and d.revoked_at is null for update of d;
  if not found then raise exception 'not_found'; end if;
  select * into command from public.commands where idempotency_key=p_key;
  if found then
    if command.device_id<>p_device or command.kind<>p_kind or coalesce((command.payload->>'minutes')::integer,0)<>coalesce(p_minutes,0) then raise exception 'idempotency_conflict'; end if;
    return command;
  end if;
  if p_kind not in ('lock','unlock','grant_time') or (p_kind='grant_time' and (p_minutes is null or p_minutes not in (15,30))) then raise exception 'invalid_command'; end if;
  insert into public.commands(device_id,kind,payload,idempotency_key,issued_by)
  values(p_device,p_kind,case when p_kind='grant_time' then jsonb_build_object('minutes',p_minutes) else '{}'::jsonb end,p_key,p_actor) returning * into command;
  if p_kind in ('lock','unlock') then update public.devices set desired_locked=p_kind='lock' where id=p_device; end if;
  insert into public.audit_log(child_id,actor_id,ip,action,before_value,after_value)
  values(device.child_id,p_actor,p_ip,'command_'||p_kind,jsonb_build_object('desired_locked',device.desired_locked),jsonb_build_object('command_id',command.id,'payload',command.payload));
  return command;
end $$;

create function public.ogk_decide_request(p_actor uuid,p_request uuid,p_decision text,p_expected integer,p_document jsonb,p_payload text,p_signature text,p_public_key text,p_ip inet) returns public.requests language plpgsql security definer set search_path='' as $$
declare request public.requests;
begin
  select r.* into request from public.requests r join public.children c on c.id=r.child_id where r.id=p_request and c.parent_id=p_actor and c.deleted_at is null for update of r;
  if not found then raise exception 'not_found'; end if;
  if p_decision not in ('approved','rejected') then raise exception 'invalid_decision'; end if;
  if request.status<>'pending' then return request; end if;
  if p_decision='approved' and request.kind='time' then
    perform public.ogk_issue_command(p_actor,request.device_id,'grant_time',request.minutes,request.id,p_ip);
  elsif p_decision='approved' then
    perform public.ogk_save_policy(p_actor,request.child_id,p_expected,p_document,p_payload,p_signature,p_public_key,p_ip);
  end if;
  update public.requests set status=p_decision,decided_by=p_actor,decided_at=now() where id=p_request returning * into request;
  insert into public.audit_log(child_id,actor_id,ip,action,before_value,after_value)
  values(request.child_id,p_actor,p_ip,'request_'||p_decision,'"pending"',jsonb_build_object('request_id',request.id,'status',p_decision));
  return request;
end $$;

create function public.ogk_ack_command(p_device uuid,p_command uuid,p_status text,p_result text) returns public.commands language plpgsql security definer set search_path='' as $$
declare command public.commands;
begin
  select * into command from public.commands where id=p_command and device_id=p_device for update;
  if not found then raise exception 'not_found'; end if;
  if p_status not in ('received','executed','failed') then raise exception 'invalid_status'; end if;
  if command.status in ('executed','failed') then return command; end if;
  if command.expires_at<=now() then
    update public.commands set status='failed',result='expired' where id=p_command returning * into command;
    return command;
  end if;
  update public.commands set status=p_status,received_at=coalesce(received_at,now()),executed_at=case when p_status in ('executed','failed') then now() end,result=left(p_result,500) where id=p_command returning * into command;
  return command;
end $$;

create function public.ogk_ingest_events(p_device uuid,p_generation integer,p_batch uuid,p_digest text,p_events jsonb) returns jsonb language plpgsql security definer set search_path='' as $$
declare device public.devices; child public.children; old_digest text; item jsonb;
begin
  select * into device from public.devices where id=p_device and revoked_at is null for update;
  if not found then raise exception 'not_found'; end if;
  select * into child from public.children where id=device.child_id for update;
  if child.deleted_at is not null or child.purge_generation<>p_generation then raise exception 'purge_required'; end if;
  select digest into old_digest from public.event_batches where device_id=p_device and batch_id=p_batch;
  if found then
    if old_digest<>p_digest then raise exception 'idempotency_conflict'; end if;
    return jsonb_build_object('accepted',0,'duplicate',true,'generation',child.purge_generation);
  end if;
  if jsonb_typeof(p_events)<>'array' or jsonb_array_length(p_events)>200 then raise exception 'invalid_events'; end if;
  for item in select value from jsonb_array_elements(p_events) loop
    if jsonb_typeof(item)<>'object' or (select count(*) from jsonb_object_keys(item))<>7
      or not item ?& array['ts','device_id','child_id','type','subject','duration_sec','policy_id'] then raise exception 'invalid_event_fields'; end if;
    if (item->>'device_id')::uuid<>p_device or (item->>'child_id')::uuid<>device.child_id then raise exception 'invalid_event_scope'; end if;
    if (item->>'ts')::timestamptz < now()-interval '90 days' or (item->>'ts')::timestamptz > now()+interval '5 minutes' then raise exception 'invalid_event_time'; end if;
    if item->>'policy_id' is not null and not exists(select 1 from public.policies p where p.id=(item->>'policy_id')::uuid and p.child_id=device.child_id) then raise exception 'invalid_policy_scope'; end if;
    insert into public.events(ts,device_id,child_id,type,subject,duration_sec,policy_id)
    values((item->>'ts')::timestamptz,p_device,device.child_id,item->>'type',item->>'subject',(item->>'duration_sec')::integer,(item->>'policy_id')::uuid);
  end loop;
  insert into public.event_batches(device_id,batch_id,digest) values(p_device,p_batch,p_digest);
  return jsonb_build_object('accepted',jsonb_array_length(p_events),'duplicate',false,'generation',child.purge_generation);
end $$;

create function public.ogk_revoke_device(p_actor uuid,p_device uuid,p_ip inet) returns uuid language plpgsql security definer set search_path='' as $$
declare device public.devices;
begin
  select d.* into device from public.devices d join public.children c on c.id=d.child_id
  where d.id=p_device and c.parent_id=p_actor and c.deleted_at is null for update of d;
  if not found then raise exception 'not_found'; end if;
  update public.devices set revoked_at=coalesce(revoked_at,now()) where id=p_device;
  update public.commands set status='failed',result='device_revoked' where device_id=p_device and status in ('pending','received');
  delete from auth.sessions where user_id=device.auth_user_id;
  insert into public.audit_log(child_id,actor_id,ip,action,before_value,after_value)
    values(device.child_id,p_actor,p_ip,'device_revoked',jsonb_build_object('device_id',p_device,'revoked',device.revoked_at is not null),jsonb_build_object('device_id',p_device,'revoked',true));
  return device.auth_user_id;
end $$;

create function public.ogk_delete_child(p_actor uuid,p_child uuid,p_ip inet) returns jsonb language plpgsql security definer set search_path='' as $$
declare child public.children;
begin
  select * into child from public.children where id=p_child and parent_id=p_actor for update;
  if not found then raise exception 'not_found'; end if;
  if child.deleted_at is null then
    update public.children set deleted_at=now(),purge_generation=purge_generation+1 where id=p_child returning * into child;
    delete from public.events where child_id=p_child;
    delete from public.event_batches where device_id in(select id from public.devices where child_id=p_child);
    delete from public.requests where child_id=p_child;
    delete from public.commands where device_id in(select id from public.devices where child_id=p_child);
    delete from public.policies where child_id=p_child;
    delete from public.audit_log where child_id=p_child;
    delete from public.enrollment_codes where child_id=p_child;
    -- Minimal tombstone survives until every enrolled device confirms cache erasure.
    update public.children set name_cipher='',age=3 where id=p_child;
  end if;
  if not exists(select 1 from public.devices where child_id=p_child and purge_acked_generation<child.purge_generation) then
    delete from public.children where id=p_child;
    return jsonb_build_object('child_id',p_child,'purge_generation',child.purge_generation,'purge_pending',false);
  end if;
  return jsonb_build_object('child_id',p_child,'purge_generation',child.purge_generation,'purge_pending',true);
end $$;

create function public.ogk_purge_ack(p_device uuid,p_generation integer,p_recovery_hash text default null) returns jsonb language plpgsql security definer set search_path='' as $$
declare child public.children; device public.devices;
begin
  select * into device from public.devices where id=p_device for update;
  if not found then raise exception 'not_found'; end if;
  if p_recovery_hash is not null and p_recovery_hash is distinct from device.purge_token_hash then raise exception 'not_found'; end if;
  select * into child from public.children where id=device.child_id for update;
  if (child.deleted_at is null and device.revoked_at is null) or child.purge_generation<>p_generation then raise exception 'invalid_generation'; end if;
  update public.devices set purge_acked_generation=p_generation,revoked_at=now(),fingerprint_hash='',name_cipher='',used_seconds=0 where id=p_device;
  -- A revoked device is removed only after its narrow recovery credential
  -- acknowledges local erasure. It cannot regain its former API privileges.
  delete from public.enrollment_codes where device_id=p_device;
  delete from public.devices where id=p_device;
  if child.deleted_at is not null and not exists(select 1 from public.devices where child_id=child.id and purge_acked_generation<p_generation) then
    delete from public.children where id=child.id;
  end if;
  return jsonb_build_object('purged',true,'generation',p_generation);
end $$;

create function public.ogk_heartbeat(p_device uuid,p_used integer,p_policy integer,p_locked boolean,p_limit integer) returns jsonb language plpgsql security definer set search_path='' as $$
declare device public.devices; child public.children; latest integer; today date; timezone text;
begin
  select * into device from public.devices where id=p_device and revoked_at is null for update;
  if not found then raise exception 'not_found'; end if;
  select * into child from public.children where id=device.child_id;
  select coalesce(document->>'timezone','Asia/Bangkok'),version into timezone,latest from public.policies where child_id=child.id order by version desc limit 1;
  today:=(now() at time zone coalesce(timezone,'Asia/Bangkok'))::date;
  update public.devices set last_seen=now(),policy_version=p_policy,locked=p_locked,
    used_seconds=case when usage_date=today then greatest(used_seconds,p_used) else p_used end,
    usage_date=today,effective_limit_seconds=p_limit where id=p_device;
  update public.commands set status='failed',result='expired' where device_id=p_device and status in ('pending','received') and expires_at<=now();
  return jsonb_build_object('server_time',now(),'policy_version',coalesce(latest,0),'generation',child.purge_generation,
    'purge_required',child.deleted_at is not null,
    'commands',coalesce((select jsonb_agg(to_jsonb(command) order by command.created_at) from public.commands command where command.device_id=p_device and command.status in ('pending','received') and command.expires_at>now()),'[]'::jsonb));
end $$;

create function public.ogk_reports(p_child uuid,p_period text) returns jsonb language plpgsql security definer set search_path='' as $$
declare timezone text; days integer; local_start timestamp; local_end timestamp; start_time timestamptz; end_time timestamptz; output jsonb;
begin
  if p_period not in ('today','week','month') then raise exception 'invalid_period'; end if;
  select coalesce(document->>'timezone','Asia/Bangkok') into timezone from public.policies where child_id=p_child order by version desc limit 1;
  timezone:=coalesce(timezone,'Asia/Bangkok');
  days:=case p_period when 'today' then 1 when 'week' then 7 else 30 end;
  local_end:=date_trunc('day',now() at time zone timezone)+interval '1 day';
  local_start:=local_end-make_interval(days=>days);
  start_time:=local_start at time zone timezone;
  end_time:=local_end at time zone timezone;
  with scoped as (select * from public.events where child_id=p_child and ts>=start_time and ts<end_time),
  app_totals as (select subject as name,sum(duration_sec)::bigint as seconds from scoped where type='app_stop' group by subject order by seconds desc,subject limit 10),
  domain_totals as (select subject as hostname,count(*) filter(where type='domain_query') as queries,count(*) filter(where type='blocked_domain') as blocked from scoped where type in ('domain_query','blocked_domain') group by subject order by queries desc,blocked desc,subject limit 10),
  periods as (select generate_series(local_start,local_end-case when p_period='today' then interval '1 hour' else interval '1 day' end,case when p_period='today' then interval '1 hour' else interval '1 day' end) as point),
  chart as (select to_char(point,case when p_period='today' then 'HH24"h"' else 'DD/MM' end) as label,
    coalesce((select sum(duration_sec) from scoped where type='app_stop' and date_trunc(case when p_period='today' then 'hour' else 'day' end,ts at time zone timezone)=point),0)::bigint as seconds from periods order by point),
  recent as (select * from scoped order by ts desc limit 100)
  select jsonb_build_object('child_id',p_child,'period',p_period,
    'total_seconds',coalesce((select sum(duration_sec) from scoped where type='app_stop'),0),
    'blocked_count',(select count(*) from scoped where type in ('blocked_app','blocked_domain')),
    'chart',coalesce((select jsonb_agg(to_jsonb(chart)) from chart),'[]'::jsonb),
    'apps',coalesce((select jsonb_agg(to_jsonb(app_totals)) from app_totals),'[]'::jsonb),
    'domains',coalesce((select jsonb_agg(to_jsonb(domain_totals)) from domain_totals),'[]'::jsonb),
    'events',coalesce((select jsonb_agg(to_jsonb(recent)) from recent),'[]'::jsonb)) into output;
  return output;
end $$;

create function public.ogk_retention() returns void language plpgsql security definer set search_path='' as $$
begin
  delete from public.events where ts<now()-interval '90 days';
  delete from public.event_batches where received_at<now()-interval '90 days';
  delete from public.requests where created_at<now()-interval '90 days' and status<>'pending';
  delete from public.audit_log where at<now()-interval '90 days';
  delete from public.commands where created_at<now()-interval '90 days';
  delete from public.browser_sessions where expires_at<now();
  delete from public.enrollment_codes where expires_at<now()-interval '1 day';
  delete from public.api_rate_limits where window_start<now()-interval '1 day';
end $$;
select cron.schedule('ogk-retention-90-days','17 2 * * *','select public.ogk_retention()');

-- Auth/native-device queries cannot invoke privileged transaction helpers.
do $$ declare fn record; begin
  for fn in select p.oid::regprocedure as signature from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and p.proname like 'ogk_%' and p.proname<>'ogk_password_verification' loop
    execute format('revoke all on function %s from public,anon,authenticated',fn.signature);
    execute format('grant execute on function %s to service_role',fn.signature);
  end loop;
end $$;
alter publication supabase_realtime add table public.commands;
