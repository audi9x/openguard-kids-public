begin;
create extension if not exists pgtap with schema extensions;
select no_plan();

select ok(not has_table_privilege('anon','ogk_private.login_attempts','select'),'anonymous callers cannot read login state');
select ok(not has_table_privilege('authenticated','ogk_private.login_attempts','select'),'signed-in callers cannot read login state');
select ok(not has_function_privilege('authenticated','public.ogk_login_begin(text)','execute'),'browser JWT cannot acquire a login lease');
select ok(not has_function_privilege('anon','public.ogk_login_finish(text,uuid,text)','execute'),'anonymous caller cannot complete a login');
select ok(has_function_privilege('service_role','public.ogk_login_begin(text)','execute'),'Edge service can acquire login leases');
select is(ogk_private.login_lock_seconds(),900,'default runtime lock is exactly 15 minutes');

select ok(not has_function_privilege('authenticated','ogk_private.login_lock_seconds()','execute'),'browser callers cannot configure the lock duration');
-- This replacement exists only in this rollback test transaction. There is no
-- short-duration branch, setting or secret in the deployed production helper.
create or replace function ogk_private.login_lock_seconds() returns integer
language sql stable set search_path = '' as $$ select 10 $$;
select is(ogk_private.login_lock_seconds(),10,'rollback test transaction temporarily uses 10 seconds');

create function pg_temp.fail_login(p_key text) returns jsonb language plpgsql as $$
declare gate jsonb;
begin
  gate := public.ogk_login_begin(p_key);
  if gate->>'status' <> 'allowed' then raise exception 'test_login_not_allowed'; end if;
  return public.ogk_login_finish(p_key,(gate->>'lease')::uuid,'failure');
end $$;
create temporary table login_fixture(label text primary key,state jsonb);

select is(pg_temp.fail_login(repeat('a',64))->>'status','ok','first wrong password leaves login available');
select is(pg_temp.fail_login(repeat('a',64))->>'status','ok','second wrong password leaves login available');
select is(pg_temp.fail_login(repeat('a',64))->>'status','ok','third wrong password leaves login available');
select is(pg_temp.fail_login(repeat('a',64))->>'status','ok','fourth wrong password leaves login available');
select is((select failures::integer from ogk_private.login_attempts where account_hash=repeat('a',64)),4,'four completed failures are retained');
insert into login_fixture values('fifth',pg_temp.fail_login(repeat('a',64)));
select is((select state->>'status' from login_fixture where label='fifth'),'locked','fifth consecutive wrong password locks the account');
select is((select (state->>'retry_after_seconds')::integer from login_fixture where label='fifth'),10,'test lock lasts exactly 10 seconds');
select is(public.ogk_login_begin(repeat('a',64))->>'status','locked','precheck rejects further attempts while locked');
select is((select failures::integer from ogk_private.login_attempts where account_hash=repeat('a',64)),5,'rejected prechecks do not increase the failure counter');
insert into login_fixture values('independent',public.ogk_login_begin(repeat('b',64)));
select is((select state->>'status' from login_fixture where label='independent'),'allowed','a different account remains usable');
select is(public.ogk_login_begin(repeat('b',64))->>'status','busy','another verification cannot overlap an active lease');
select is(public.ogk_login_finish(repeat('b',64),(select (state->>'lease')::uuid from login_fixture where label='independent'),'success')->>'status','ok','success completes only the matching lease');

select pg_sleep(10.1);
insert into login_fixture values('expired',public.ogk_login_begin(repeat('a',64)));
select is((select state->>'status' from login_fixture where label='expired'),'allowed','an actual 10-second wait reopens login');
select is((select failures::integer from ogk_private.login_attempts where account_hash=repeat('a',64)),0,'expired lock starts a new failure sequence');
select is(public.ogk_login_finish(repeat('a',64),(select (state->>'lease')::uuid from login_fixture where label='expired'),'success')->>'status','ok','correct verification is accepted after expiry');
select is(pg_temp.fail_login(repeat('a',64))->>'status','ok','wrong password after success is the first failure');
select is((select failures::integer from ogk_private.login_attempts where account_hash=repeat('a',64)),1,'successful login reset the prior counter');

insert into login_fixture values('old-lease',public.ogk_login_begin(repeat('c',64)));
update ogk_private.login_attempts set attempt_until=clock_timestamp()-interval '1 second' where account_hash=repeat('c',64);
insert into login_fixture values('new-lease',public.ogk_login_begin(repeat('c',64)));
select is(public.ogk_login_finish(repeat('c',64),(select (state->>'lease')::uuid from login_fixture where label='old-lease'),'success')->>'status','stale','expired verification cannot bypass a newer lease');
select is(public.ogk_login_finish(repeat('c',64),(select (state->>'lease')::uuid from login_fixture where label='new-lease'),'failure')->>'status','ok','current lease can complete after a stale response');
select is(public.ogk_login_finish(repeat('c',64),(select (state->>'lease')::uuid from login_fixture where label='new-lease'),'success')->>'status','stale','completed leases cannot be replayed to reset failures');
select is(public.ogk_login_finish(repeat('c',64),null,'success')->>'status','stale','null lease cannot reset failures');
select is((select failures::integer from ogk_private.login_attempts where account_hash=repeat('c',64)),1,'stale and null completions preserve the failure counter');

insert into login_fixture values('cancel',public.ogk_login_begin(repeat('d',64)));
select is(public.ogk_login_finish(repeat('d',64),(select (state->>'lease')::uuid from login_fixture where label='cancel'),'cancel')->>'status','ok','provider outages release the verification lease');
select is((select failures::integer from ogk_private.login_attempts where account_hash=repeat('d',64)),0,'transport failures do not count as wrong passwords');

create or replace function ogk_private.login_lock_seconds() returns integer
language sql stable set search_path = '' as $$ select 900 $$;
select is(ogk_private.login_lock_seconds(),900,'production definition is restored before the 900-second assertions');
select pg_temp.fail_login(repeat('e',64));
select pg_temp.fail_login(repeat('e',64));
select pg_temp.fail_login(repeat('e',64));
select pg_temp.fail_login(repeat('e',64));
insert into login_fixture values('production',pg_temp.fail_login(repeat('e',64)));
select is((select (state->>'retry_after_seconds')::integer from login_fixture where label='production'),900,'production fifth failure returns 900 seconds');
select ok((select locked_until>clock_timestamp()+interval '899 seconds' and locked_until<=clock_timestamp()+interval '900 seconds' from ogk_private.login_attempts where account_hash=repeat('e',64)),'authoritative timestamp stores a 15-minute lock');
select throws_ok($$select public.ogk_login_begin('invalid')$$,'P0001','invalid_login_key','malformed account hashes are rejected');
select throws_ok($$select public.ogk_login_finish(repeat('e',64),gen_random_uuid(),null)$$,'P0001','invalid_login_outcome','null completion outcome is rejected');

select * from finish();
rollback;
