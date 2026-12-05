-- Installed only by the Local LAN project. Keep the three name changes atomic.
create function public.ogk_rename_family(
    p_parent uuid, p_child uuid, p_device uuid,
    p_parent_name text, p_child_name text, p_device_name text
) returns boolean language plpgsql set search_path = '' as $$
begin
    perform 1 from public.children c
        join public.devices d on d.child_id = c.id
        where c.id = p_child and c.parent_id = p_parent and c.deleted_at is null
          and d.id = p_device and d.auth_user_id is not null and d.revoked_at is null
        for update of c, d;
    if not found then return false; end if;

    update public.profiles set name_cipher = p_parent_name where id = p_parent;
    update public.children set name_cipher = p_child_name where id = p_child;
    update public.devices set name_cipher = p_device_name where id = p_device;
    return true;
end;
$$;

revoke all on function public.ogk_rename_family(uuid, uuid, uuid, text, text, text) from public, anon, authenticated;
grant execute on function public.ogk_rename_family(uuid, uuid, uuid, text, text, text) to service_role;
