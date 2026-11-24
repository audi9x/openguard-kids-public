-- Additive 0.1.8 contract. Existing event fields, RLS, ingestion idempotency and
-- old Agent reports remain valid. Website durations are exclusive of app_stop.
alter table public.events drop constraint events_type_check;
alter table public.events add constraint events_type_check check
(type in ('app_start','app_stop','domain_query','blocked_app','blocked_domain',
'quota_warning','locked','unlock_request','override_granted','website_usage'));
alter table public.devices add column runtime_status jsonb not null default '{}'::jsonb
check (jsonb_typeof(runtime_status)='object');
alter table public.devices add column runtime_status_at timestamptz;

create or replace function public.ogk_reports(p_child uuid,p_period text) returns jsonb language plpgsql security definer set search_path='' as $$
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
  domain_totals as (select subject as hostname,count(*) filter(where type='domain_query') as queries,count(*) filter(where type='blocked_domain') as blocked,(sum(duration_sec) filter(where type='website_usage'))::bigint as seconds from scoped where type in ('domain_query','blocked_domain','website_usage') group by subject order by seconds desc,queries desc,blocked desc,subject limit 10),
  periods as (select generate_series(local_start,local_end-case when p_period='today' then interval '1 hour' else interval '1 day' end,case when p_period='today' then interval '1 hour' else interval '1 day' end) as point),
  chart as (select to_char(point,case when p_period='today' then 'HH24"h"' else 'DD/MM' end) as label,
    coalesce((select sum(duration_sec) from scoped where type in ('app_stop','website_usage') and date_trunc(case when p_period='today' then 'hour' else 'day' end,ts at time zone timezone)=point),0)::bigint as seconds from periods order by point),
  recent as (select * from scoped order by ts desc limit 100)
  select jsonb_build_object('child_id',p_child,'period',p_period,
    'total_seconds',coalesce((select sum(duration_sec) from scoped where type in ('app_stop','website_usage')),0),
    'blocked_count',(select count(*) from scoped where type in ('blocked_app','blocked_domain')),
    'chart',coalesce((select jsonb_agg(to_jsonb(chart)) from chart),'[]'::jsonb),
    'apps',coalesce((select jsonb_agg(to_jsonb(app_totals)) from app_totals),'[]'::jsonb),
    'domains',coalesce((select jsonb_agg(to_jsonb(domain_totals)) from domain_totals),'[]'::jsonb),
    'website_tracking',jsonb_build_object('connected',coalesce((select bool_or(coalesce((runtime_status->>'website_tracking')::boolean,false) and last_seen>now()-interval '130 seconds' and runtime_status_at>now()-interval '130 seconds') from public.devices where child_id=p_child and revoked_at is null),false),'checked_at',(select max(runtime_status_at) from public.devices where child_id=p_child and revoked_at is null)),
    'events',coalesce((select jsonb_agg(to_jsonb(recent)) from recent),'[]'::jsonb)) into output;
  return output;
end $$;
