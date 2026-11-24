begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;
select plan(33);

select ok((select bool_and(relrowsecurity) from pg_class join pg_namespace on pg_namespace.oid=pg_class.relnamespace
  where nspname='public' and relname in ('profiles','children','devices','policies','requests','commands','events','event_batches','audit_log','browser_sessions','enrollment_codes','api_rate_limits')), 'RLS is enabled on every exposed application table');
select ok(not has_function_privilege('anon','public.ogk_reports(uuid,text)','execute'), 'anonymous callers cannot execute report aggregation');
select ok(not has_function_privilege('authenticated','public.ogk_issue_command(uuid,uuid,text,integer,uuid,inet)','execute'), 'authenticated callers cannot invoke privileged command helper');
select ok(not has_table_privilege('authenticated','public.browser_sessions','select'), 'browser session credentials are inaccessible to API roles');
select is((select array_agg(column_name::text order by ordinal_position) from information_schema.columns where table_schema='public' and table_name='events'),
  array['ts','device_id','child_id','type','subject','duration_sec','policy_id'], 'event table contains exactly the seven permitted fields');

insert into auth.users(id,email) values('10000000-0000-4000-8000-000000000001','parent-fixture@example.test'),('10000000-0000-4000-8000-000000000002','other-fixture@example.test');
insert into public.profiles(id,name_cipher) values('10000000-0000-4000-8000-000000000001','encrypted-test-fixture'),('10000000-0000-4000-8000-000000000002','encrypted-test-fixture');
insert into public.children(id,parent_id,name_cipher,age) values('20000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000001','encrypted-test-fixture',10);
insert into public.devices(id,child_id,name_cipher,fingerprint_hash) values('30000000-0000-4000-8000-000000000001','20000000-0000-4000-8000-000000000001','encrypted-test-fixture','fingerprint-test-fixture');
create function pg_temp.write_fixture_policy(p_expected integer,p_schools jsonb,p_mismatch boolean default false)
returns void language plpgsql as $$
declare document jsonb := jsonb_build_object('web',jsonb_build_object('schoolDomains',p_schools)); payload jsonb;
begin
  payload:=jsonb_build_object('policy_id',gen_random_uuid(),'child_id','20000000-0000-4000-8000-000000000001',
    'version',p_expected+1,'document',case when p_mismatch then '{}'::jsonb else document end);
  perform public.ogk_save_policy('10000000-0000-4000-8000-000000000001','20000000-0000-4000-8000-000000000001',
    p_expected,document,payload::text,'test-signature','test-public-key','127.0.0.1');
end $$;
select lives_ok($$select pg_temp.write_fixture_policy(0,'[]')$$,'initial policy is persisted through the real transaction helper');
select lives_ok($$select pg_temp.write_fixture_policy(1,'["school.example.edu"]')$$,'policy update can add a permanent school exemption');
select throws_ok($$select pg_temp.write_fixture_policy(2,'[]')$$,'P0001','protected_school_exemption','later policy cannot remove the school exemption');
select throws_ok($$select pg_temp.write_fixture_policy(2,'["school.example.edu"]',true)$$,'P0001','invalid_policy_envelope','signed payload document must equal the document being persisted');
select is((select count(*) from public.audit_log where child_id='20000000-0000-4000-8000-000000000001' and action='policy_updated'),2::bigint,'successful policy writes record audit exactly once');

insert into public.enrollment_codes(code_hash,child_id,device_name_cipher,expires_at)
  values('expired-test-fixture','20000000-0000-4000-8000-000000000001','encrypted-test-fixture',now()-interval '1 minute');
select throws_ok($$select public.ogk_redeem_enrollment('expired-test-fixture','fingerprint-test-fixture',null,gen_random_uuid())$$,'P0001','invalid_enrollment','expired enrollment cannot be redeemed');

select throws_ok($$select public.ogk_issue_command('10000000-0000-4000-8000-000000000002','30000000-0000-4000-8000-000000000001','lock',null,gen_random_uuid(),'127.0.0.1')$$,'P0001','not_found','ownership is checked inside command transaction');
select lives_ok($$select public.ogk_issue_command('10000000-0000-4000-8000-000000000001','30000000-0000-4000-8000-000000000001','grant_time',15,'40000000-0000-4000-8000-000000000001','127.0.0.1')$$,'owner issues a command');
select lives_ok($$select public.ogk_issue_command('10000000-0000-4000-8000-000000000001','30000000-0000-4000-8000-000000000001','grant_time',15,'40000000-0000-4000-8000-000000000001','127.0.0.1')$$,'a retried identical command is accepted idempotently');
select is((select count(*) from public.commands where idempotency_key='40000000-0000-4000-8000-000000000001'),1::bigint,'retry creates one persisted command');
select throws_ok($$select public.ogk_issue_command('10000000-0000-4000-8000-000000000001','30000000-0000-4000-8000-000000000001','grant_time',30,'40000000-0000-4000-8000-000000000001','127.0.0.1')$$,'P0001','idempotency_conflict','conflicting command retry is rejected');

select lives_ok($$select public.ogk_ingest_events('30000000-0000-4000-8000-000000000001',0,'50000000-0000-4000-8000-000000000001','test-content-digest',
  jsonb_build_array(jsonb_build_object('ts',now(),'device_id','30000000-0000-4000-8000-000000000001','child_id','20000000-0000-4000-8000-000000000001','type','app_stop','subject','Notepad','duration_sec',30,'policy_id',null)))$$,'a scoped batch is accepted');
select lives_ok($$select public.ogk_ingest_events('30000000-0000-4000-8000-000000000001',0,'50000000-0000-4000-8000-000000000001','test-content-digest','[]')$$,'an identical batch digest is handled idempotently');
select is((select count(*) from public.events where device_id='30000000-0000-4000-8000-000000000001'),1::bigint,'batch retry does not duplicate activity');
select throws_ok($$select public.ogk_ingest_events('30000000-0000-4000-8000-000000000001',1,gen_random_uuid(),'different','[]')$$,'P0001','purge_required','old or inconsistent deletion generation cannot ingest events');

select ok(not has_column_privilege('authenticated','public.devices','purge_token_hash','select'),'purge credential hashes are not selectable by authenticated roles');
update public.devices set purge_token_hash=repeat('a',64),revoked_at=now() where id='30000000-0000-4000-8000-000000000001';
select throws_ok($$select public.ogk_purge_ack('30000000-0000-4000-8000-000000000001',0,repeat('b',64))$$,'P0001','not_found','wrong recovery secret cannot acknowledge erasure');
select lives_ok($$select public.ogk_purge_ack('30000000-0000-4000-8000-000000000001',0,repeat('a',64))$$,'a revoked device can acknowledge generation zero through recovery');
select is((select count(*) from public.events where device_id='30000000-0000-4000-8000-000000000001'),1::bigint,'revocation cache erasure preserves historical server events');
select lives_ok($$select public.ogk_purge_ack('30000000-0000-4000-8000-000000000001',0,repeat('a',64))$$,'a lost erasure acknowledgment can be retried idempotently');
select throws_ok($$select public.ogk_purge_ack('30000000-0000-4000-8000-000000000099',0,repeat('a',64))$$,'P0001','not_found','a recovery credential cannot acknowledge another device');
select ok(not has_function_privilege('authenticated','public.ogk_lookup_purge(uuid)','execute'),'recovery hash lookup is confined to the Edge service');

do $$ begin
  for attempt in 1..5 loop
    perform public.ogk_password_verification('{"user_id":"10000000-0000-4000-8000-000000000001","valid":false}');
  end loop;
end $$;
select is((select failures from ogk_private.password_attempts where user_id='10000000-0000-4000-8000-000000000001'),5,'five bad passwords are recorded atomically');
select ok((select locked_until=now()+interval '15 minutes' from ogk_private.password_attempts where user_id='10000000-0000-4000-8000-000000000001'),'fifth failure starts the exact fifteen-minute lockout');
select is(public.ogk_password_verification('{"user_id":"10000000-0000-4000-8000-000000000001","valid":true}')->>'decision','reject','a correct password cannot bypass an active lockout');
update ogk_private.password_attempts set locked_until=now()-interval '1 second' where user_id='10000000-0000-4000-8000-000000000001';
select is(public.ogk_password_verification('{"user_id":"10000000-0000-4000-8000-000000000001","valid":true}')->>'decision','continue','correct authentication resumes after lockout expires');
select is((select failures from ogk_private.password_attempts where user_id='10000000-0000-4000-8000-000000000001'),0,'successful authentication resets the failure counter');
select ok(exists(select 1 from cron.job where jobname='ogk-retention-90-days'),'daily retention task is registered');

select * from finish();
rollback;
