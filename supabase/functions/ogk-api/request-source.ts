import { isIP } from 'node:net';

function singleIp(value: string | null) {
  const ip = value?.trim().toLowerCase();
  return ip && isIP(ip) ? ip : undefined;
}

export function requestSources(request: Request, runtimeURL: string) {
  let managedCloud = false;
  try {
    const url = new URL(runtimeURL);
    managedCloud = url.protocol === 'https:' && /^[a-z0-9-]+\.supabase\.co$/i.test(url.hostname);
  } catch { /* Unknown ingress shares a conservative fallback peer bucket. */ }
  // The server-side runtime URL, never caller Host/Origin, selects the ingress.
  // Hosted Supabase sets CF-Connecting-IP at its platform boundary. Local Kong
  // appends its peer to XFF and must ignore caller-supplied Cloudflare headers.
  // https://supabase.com/docs/guides/api/query-plans
  // https://developers.cloudflare.com/fundamentals/reference/http-headers/
  const peer = managedCloud
    ? singleIp(request.headers.get('cf-connecting-ip'))
    : singleIp(request.headers.get('x-forwarded-for')?.split(',').at(-1) ?? null);
  // This label is NOT proof that a direct caller traversed Vercel. It only adds
  // a second, tighter budget; the trusted peer floor is always charged first.
  // https://vercel.com/docs/headers/request-headers
  const client = singleIp(request.headers.get('x-vercel-forwarded-for'));
  return { peer: peer ?? '127.0.0.1', client };
}
