-- Counts only. Never export key hashes, raw IPs, request headers or user data.
select bucket, count(*) as active_buckets, sum(attempts) as attempts,
  max(attempts) as largest_bucket
from public.api_rate_limits
where bucket in ('parent_auth','parent_auth_client')
  and window_start >= now() - interval '15 minutes'
group by bucket order by bucket;
