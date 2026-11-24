-- Explicit read-only Cloud verification; no test clock, GUC or state mutation.
select
  substring(lower(pg_get_functiondef('ogk_private.login_lock_seconds()'::regprocedure)) from 'select[[:space:]]+([0-9]+)')::integer as production_lock_seconds,
  position('select 10' in lower(pg_get_functiondef('ogk_private.login_lock_seconds()'::regprocedure))) = 0 as no_short_duration_branch,
  (select relrowsecurity from pg_class where oid='ogk_private.login_attempts'::regclass) as login_state_rls,
  not has_table_privilege('anon','ogk_private.login_attempts','select') as anon_state_denied,
  not has_table_privilege('authenticated','ogk_private.login_attempts','select') as authenticated_state_denied,
  not has_function_privilege('anon','public.ogk_login_begin(text)','execute') as anon_rpc_denied,
  not has_function_privilege('authenticated','public.ogk_login_begin(text)','execute') as authenticated_rpc_denied,
  has_function_privilege('service_role','public.ogk_login_begin(text)','execute') as service_rpc_allowed,
  to_regprocedure('public.ogk_login_begin(text)') is not null as login_rpc_deployed;
