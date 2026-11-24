create policy ogk_receive_policy_notifications on realtime.messages
  for select to authenticated using (
    extension = 'broadcast' and topic = (select realtime.topic()) and
    case when topic ~ '^ogk-policy-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
      then ogk_private.views_child(substring(topic from 12)::uuid)
      else false
    end
  );

create function ogk_private.notify_policy_change() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  perform realtime.send(jsonb_build_object('version', new.version),
    'policy_changed', 'ogk-policy-' || new.child_id::text, true);
  return null;
exception when others then
  -- The signed policy remains durable when the optional wakeup is unavailable.
  raise warning 'OpenGuard policy wakeup failed (SQLSTATE %)', sqlstate;
  return null;
end $$;

revoke all on function ogk_private.notify_policy_change() from public, anon, authenticated;

create trigger ogk_policy_realtime_after_insert after insert on public.policies
  for each row execute function ogk_private.notify_policy_change();
