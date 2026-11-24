-- Restrict transport credentials and preserve activity when only a device is
-- revoked. A short-lived hash receipt makes cache-erasure acknowledgments
-- retryable without restoring device access.
alter table public.devices add column cache_purged_at timestamptz;

create table ogk_private.purge_receipts (
  device_id uuid primary key,
  token_hash text not null,
  generation integer not null,
  expires_at timestamptz not null default now()+interval '7 days'
);
alter table ogk_private.purge_receipts enable row level security;
revoke all on ogk_private.purge_receipts from public,anon,authenticated;

revoke select on public.devices from authenticated;
grant select(id,child_id,name_cipher,last_seen,used_seconds,effective_limit_seconds,usage_date,
  policy_version,desired_locked,locked,revoked_at,purge_acked_generation,created_at,cache_purged_at)
  on public.devices to authenticated;

create function public.ogk_lookup_purge(p_device uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare device public.devices; child public.children; receipt ogk_private.purge_receipts;
begin
  select * into device from public.devices where id=p_device;
  if found and device.purge_token_hash is not null then
    select * into child from public.children where id=device.child_id;
    return jsonb_build_object('token_hash',device.purge_token_hash,'generation',child.purge_generation,
      'purge_required',child.deleted_at is not null or device.revoked_at is not null,
      'revoked',device.revoked_at is not null,'auth_user_id',device.auth_user_id,'already_purged',false);
  end if;
  select * into receipt from ogk_private.purge_receipts where device_id=p_device and expires_at>now();
  if found then
    return jsonb_build_object('token_hash',receipt.token_hash,'generation',receipt.generation,
      'purge_required',true,'revoked',true,'auth_user_id',null,'already_purged',true);
  end if;
  return null;
end $$;
revoke all on function public.ogk_lookup_purge(uuid) from public,anon,authenticated;
grant execute on function public.ogk_lookup_purge(uuid) to service_role;

create or replace function public.ogk_purge_ack(p_device uuid,p_generation integer,p_recovery_hash text default null)
returns jsonb language plpgsql security definer set search_path='' as $$
declare child public.children; device public.devices; receipt ogk_private.purge_receipts;
begin
  select * into device from public.devices where id=p_device for update;
  if not found or device.purge_token_hash is null then
    select * into receipt from ogk_private.purge_receipts
      where device_id=p_device and expires_at>now() for update;
    if found and p_recovery_hash is not null and receipt.token_hash=p_recovery_hash and receipt.generation=p_generation then
      return jsonb_build_object('purged',true,'generation',p_generation);
    end if;
    raise exception 'not_found';
  end if;
  if p_recovery_hash is not null and p_recovery_hash is distinct from device.purge_token_hash then raise exception 'not_found'; end if;
  select * into child from public.children where id=device.child_id for update;
  if (child.deleted_at is null and device.revoked_at is null) or child.purge_generation<>p_generation then raise exception 'invalid_generation'; end if;
  insert into ogk_private.purge_receipts(device_id,token_hash,generation)
    values(p_device,device.purge_token_hash,p_generation)
    on conflict(device_id) do update set token_hash=excluded.token_hash,generation=excluded.generation,expires_at=now()+interval '7 days';
  update public.devices set purge_acked_generation=p_generation,revoked_at=coalesce(revoked_at,now()),
    fingerprint_hash='',name_cipher='',purge_token_hash=null,cache_purged_at=now() where id=p_device;
  delete from auth.sessions where user_id=device.auth_user_id;
  delete from public.enrollment_codes where device_id=p_device;
  if child.deleted_at is not null and not exists(
    select 1 from public.devices where child_id=child.id and cache_purged_at is null
      and purge_acked_generation<p_generation
  ) then
    delete from public.children where id=child.id;
  end if;
  return jsonb_build_object('purged',true,'generation',p_generation);
end $$;

create or replace function public.ogk_delete_child(p_actor uuid,p_child uuid,p_ip inet)
returns jsonb language plpgsql security definer set search_path='' as $$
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
    update public.children set name_cipher='',age=3,creation_digest=null where id=p_child;
  end if;
  if not exists(select 1 from public.devices where child_id=p_child and cache_purged_at is null and purge_acked_generation<child.purge_generation) then
    delete from public.children where id=p_child;
    return jsonb_build_object('child_id',p_child,'purge_generation',child.purge_generation,'purge_pending',false);
  end if;
  return jsonb_build_object('child_id',p_child,'purge_generation',child.purge_generation,'purge_pending',true);
end $$;

select cron.schedule('ogk-purge-receipt-retention','23 2 * * *',
  'delete from ogk_private.purge_receipts where expires_at<now()');
