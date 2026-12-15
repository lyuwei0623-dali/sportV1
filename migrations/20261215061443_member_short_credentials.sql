-- Apply before deploying the V4 login release. Existing users are not rewritten.
begin;

create or replace function public.vd_member_issue(p_login_id text, p_label text, p_password_hash text)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare m public.vd_members;
begin
  if p_login_id is null or p_login_id !~ '^(VD-[0-9A-F]{12}|[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{8})$'
     or p_password_hash is null or p_password_hash !~ '^scrypt1\$[0-9a-f]{32}\$[0-9a-f]{64}$' then
    raise exception 'invalid member configuration';
  end if;
  insert into public.vd_members(login_id,label,password_hash)
    values(p_login_id,p_label,p_password_hash)
    on conflict (login_id) do nothing
    returning * into m;
  if not found then
    return jsonb_build_object('reason','login_id_conflict');
  end if;
  return jsonb_build_object('id',m.id,'expires_at',m.expires_at);
end $$;

revoke all on function public.vd_member_issue(text,text,text) from public, anon, authenticated;
grant execute on function public.vd_member_issue(text,text,text) to service_role;
commit;
