import { createReadStream } from 'node:fs';
import { readFile, stat, writeFile } from 'node:fs/promises';
import { request as forward } from 'node:http';
import { createServer } from 'node:https';
import { performance } from 'node:perf_hooks';
import { extname, resolve, sep } from 'node:path';
import { X509Certificate } from 'node:crypto';
import { readInstallerRelease } from './local-lan-release.mjs';

const state = process.argv[2];
const dist = resolve(process.argv[3]);
const config = JSON.parse(await readFile(resolve(state, 'gateway.json'), 'utf8'));
const upstream = new URL(config.upstream);
if (upstream.origin !== 'http://127.0.0.1:46321') throw new Error('Expected the Local LAN Supabase port');
const cert = await readFile(resolve(state, 'tls/server.pem'));
const key = await readFile(resolve(state, 'tls/server.key'));
const tls = { cert, key, minVersion: 'TLSv1.2' };
const pin = new X509Certificate(cert).fingerprint256.replaceAll(':', '').toLowerCase();
const mime = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8', '.woff2': 'font/woff2', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon' };
const hopHeaders = new Set(['connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailer', 'transfer-encoding', 'upgrade']);

function proxyHeaders(headers) {
  const connection = new Set(String(headers.connection || '').toLowerCase().split(',').map(header => header.trim()));
  return Object.fromEntries(Object.entries(headers).filter(([name]) => !hopHeaders.has(name) && !connection.has(name)));
}

function backendHeaders(req) {
  const headers = proxyHeaders(req.headers);
  for (const name of ['forwarded', 'x-real-ip', 'x-forwarded-for', 'x-forwarded-proto', 'x-forwarded-port',
    'x-forwarded-host', 'x-vercel-forwarded-for', 'cf-connecting-ip']) delete headers[name];
  return { ...headers, host: upstream.host, 'x-forwarded-proto': 'https', 'x-forwarded-for': req.socket.remoteAddress,
    'x-vercel-forwarded-for': req.socket.remoteAddress };
}

function json(res, status, value) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
  res.end(JSON.stringify(value));
}

function proxyApi(req, res, path) {
  const started = performance.now();
  const request = forward(upstream, { method: req.method, path, headers: backendHeaders(req) }, response => {
    const headers = proxyHeaders(response.headers);
    headers['server-timing'] = 'ogk_backend;dur=' + (performance.now() - started).toFixed(2);
    res.writeHead(response.statusCode, headers);
    response.pipe(res);
    response.on('error', () => res.destroy());
  });
  request.setTimeout(15000, () => request.destroy(Object.assign(new Error('timeout'), { code: 'ETIMEDOUT' })));
  request.on('error', error => {
    if (res.destroyed) return;
    if (res.headersSent) return res.destroy();
    json(res, error.code === 'ETIMEDOUT' ? 504 : 502, { error: { code: 'local_upstream_unavailable', message: 'Không nhận được phản hồi từ Supabase Local.' } });
  });
  res.on('close', () => { if (!res.writableFinished) request.destroy(); });
  req.pipe(request);
}

async function serveParent(req, res, pathname) {
  if (!['GET', 'HEAD'].includes(req.method)) return json(res, 405, {});
  const target = pathname.startsWith('/assets/') ? resolve(dist, '.' + pathname) : resolve(dist, 'index.html');
  if (!target.startsWith(dist + sep)) return json(res, 404, {});
  const file = await stat(target).catch(() => null);
  if (!file?.isFile()) return json(res, 404, {});
  res.writeHead(200, {
    'content-type': mime[extname(target)] || 'application/octet-stream', 'content-length': file.size,
    'x-content-type-options': 'nosniff', 'referrer-policy': 'no-referrer',
    'cache-control': pathname.startsWith('/assets/') ? 'public, max-age=31536000, immutable' : 'no-cache',
  });
  if (req.method === 'HEAD') return res.end();
  createReadStream(target).on('error', () => res.destroy()).pipe(res);
}

async function serveInstaller(req, res, pathname, origin) {
  if (!['GET', 'HEAD'].includes(req.method)) return json(res, 405, {});
  const release = await readInstallerRelease(state);
  if (!release) return json(res, 404, {});
  if (pathname === '/agent-release.json') {
    return json(res, 200, {
      version: release.version, status: 'tested', url: origin + release.pathname,
      sha256: release.sha256, bytes: release.bytes, code_signing: 'unsigned',
    });
  }
  if (pathname !== release.pathname) return json(res, 404, {});
  res.writeHead(200, {
    'content-type': 'application/octet-stream', 'content-length': release.bytes,
    'content-disposition': 'attachment; filename="OpenGuardKids-Setup.exe"',
    'x-content-type-options': 'nosniff', 'cache-control': 'private, max-age=31536000, immutable',
  });
  if (req.method === 'HEAD') return res.end();
  createReadStream(release.file).on('error', () => res.destroy()).pipe(res);
}

function setup(host, peer, serveWeb) {
  const authority = host + ':' + config.port;
  const origin = 'https://' + authority;
  const trusted = req => req.socket.remoteAddress === peer && req.headers.host === authority
    && typeof req.url === 'string' && req.url.startsWith('/') && !req.url.startsWith('//');
  const server = createServer(tls, async (req, res) => {
    try {
      if (!trusted(req)) return json(res, 403, {});
      const url = new URL(req.url, origin);
      if (url.pathname === '/healthz' && req.method === 'GET') return json(res, 200, { local: true, pin });
      if (url.pathname.startsWith('/downloads/') || (serveWeb && url.pathname === '/agent-release.json')) {
        return await serveInstaller(req, res, url.pathname, origin);
      }
      if (serveWeb && /^\/api\/[a-zA-Z0-9/_-]+$/.test(url.pathname)) {
        return proxyApi(req, res, '/functions/v1/ogk-api' + url.pathname.slice(4) + url.search);
      }
      if (/^\/functions\/v1\/ogk-api\/(?:enroll|device\/[a-zA-Z0-9/_-]+)$/.test(url.pathname)) {
        return proxyApi(req, res, url.pathname + url.search);
      }
      if (serveWeb && !url.pathname.startsWith('/api/') && !url.pathname.startsWith('/functions/')) {
        return await serveParent(req, res, url.pathname);
      }
      json(res, 404, {});
    } catch { if (!res.headersSent) json(res, 500, {}); else res.destroy(); }
  });
  server.on('upgrade', (req, socket, head) => {
    if (!trusted(req)) return socket.destroy();
    let url;
    try { url = new URL(req.url, origin); } catch { return socket.destroy(); }
    if (url.pathname !== '/realtime/v1/websocket' || req.method !== 'GET'
      || req.headers.upgrade?.toLowerCase() !== 'websocket' || (req.headers.origin && req.headers.origin !== origin)) {
      socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
      return;
    }
    const request = forward(upstream, { path: url.pathname + url.search,
      headers: { ...backendHeaders(req), connection: 'Upgrade', upgrade: 'websocket' } });
    request.setTimeout(5000, () => request.destroy());
    request.on('response', response => { response.resume(); socket.end('HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n'); });
    request.on('error', () => socket.destroy());
    socket.on('error', () => request.destroy());
    socket.on('close', () => request.destroy());
    request.on('upgrade', (response, remote, buffered) => {
      remote.setTimeout(0);
      remote.on('error', () => socket.destroy());
      remote.on('close', () => socket.destroy());
      socket.on('close', () => remote.destroy());
      const headers = [];
      for (let index = 0; index < response.rawHeaders.length; index += 2) {
        headers.push(response.rawHeaders[index] + ': ' + response.rawHeaders[index + 1]);
      }
      socket.write('HTTP/1.1 101 Switching Protocols\r\n' + headers.join('\r\n') + '\r\n\r\n');
      if (buffered.length) socket.write(buffered);
      if (head.length) remote.write(head);
      remote.pipe(socket).pipe(remote);
    });
    request.end();
  });
  return new Promise((ready, fail) => server.once('error', fail).listen(config.port, host, ready));
}

await stat(resolve(dist, 'index.html'));
await Promise.all([setup('127.0.0.1', '127.0.0.1', true), setup(config.hostIp, config.guestIp, false)]);
await writeFile(resolve(state, 'gateway.pid'), String(process.pid));
console.log('Parent Web and Agent HTTPS gateway ready.');
