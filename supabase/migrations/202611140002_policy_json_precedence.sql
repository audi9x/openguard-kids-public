-- Parenthesize extracted JSON values before applying the containment operator.
create or replace function public.ogk_save_policy(
  p_actor uuid,p_child uuid,p_expected integer,p_document jsonb,p_payload text,
  p_signature text,p_public_key text,p_ip inet
) returns public.policies language plpgsql security definer set search_path='' as $$
declare previous_policy public.policies; saved_policy public.policies; envelope jsonb := p_payload::jsonb;
begin
  perform 1 from public.children where id=p_child and parent_id=p_actor and deleted_at is null for update;
  if not found then raise exception 'not_found'; end if;
  select * into previous_policy from public.policies where child_id=p_child order by version desc limit 1;
  if coalesce(previous_policy.version,0)<>p_expected then raise exception 'version_conflict'; end if;
  if previous_policy.document is not null and not (
    (p_document->'web'->'schoolDomains') @> (previous_policy.document->'web'->'schoolDomains')
  ) then raise exception 'protected_school_exemption'; end if;
  if (envelope->>'child_id')::uuid<>p_child
    or (envelope->>'version')::integer<>p_expected+1
    or (envelope->'document')<>p_document then raise exception 'invalid_policy_envelope'; end if;
  insert into public.policies(id,child_id,version,document,payload,signature,public_key)
    values((envelope->>'policy_id')::uuid,p_child,p_expected+1,p_document,p_payload,p_signature,p_public_key)
    returning * into saved_policy;
  insert into public.audit_log(child_id,actor_id,ip,action,before_value,after_value,revision)
    values(p_child,p_actor,p_ip,'policy_updated',previous_policy.document,p_document,saved_policy.version);
  return saved_policy;
end $$;
