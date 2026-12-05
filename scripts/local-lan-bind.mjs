// Docker Desktop forwards empty HostIp bindings on all Windows interfaces.
// Re-create only this stack's port-publishing containers with explicit loopback.
import assert from 'node:assert/strict';
import { request } from 'node:http';
import { execFileSync } from 'node:child_process';

const project = 'openguard-lan';
const net = 'openguard-lan-loopback';
const services = ['db', 'kong', 'auth', 'rest', 'realtime', 'storage', 'pg_meta', 'studio', 'inbucket', 'edge_runtime'];
const names = services.map(service => 'supabase_' + service + '_' + project);
const expected = new Set(['46321', '46322', '46323', '46324', '18083']);
const socketPath = '\\\\.\\pipe\\dockerDesktopLinuxEngine';

function copyKongConfig(source, target) {
  const template = execFileSync('docker.exe', ['cp', '-a', source + ':/home/kong/.', '-'], { windowsHide: true });
  execFileSync('docker.exe', ['cp', '-a', '-', target + ':/home/kong'], { input: template, windowsHide: true });
}

function engine(method, path, body) {
  return new Promise((resolve, reject) => {
    const payload = body && JSON.stringify(body);
    const req = request({ socketPath, method, path, headers: payload ? { 'content-type': 'application/json', 'content-length': Buffer.byteLength(payload) } : {} }, async response => {
      const parts = [];
      try {
        for await (const chunk of response) parts.push(chunk);
        if (response.statusCode >= 400) throw new Error('Docker API ' + method + ' ' + path.split('?')[0] + ' HTTP ' + response.statusCode);
        resolve(parts.length ? JSON.parse(Buffer.concat(parts).toString()) : undefined);
      } catch (error) { reject(error); }
    });
    req.on('error', reject);
    req.end(payload);
  });
}

const selector = encodeURIComponent(JSON.stringify({ label: ['com.supabase.cli.project=' + project] }));
const listed = await engine('GET', '/containers/json?all=true&filters=' + selector);
const originals = listed.filter(item => item.Names.some(name => names.includes(name.slice(1))));
const existing = await Promise.all(originals.map(item => engine('GET', '/containers/' + item.Id + '/json')));
const command = process.argv[2];
if (command === 'stop') {
  const running = existing.filter(item => item.State.Running).map(item => item.Name.slice(1));
  if (running.length) execFileSync('docker.exe', ['stop', '--timeout', '25', ...running], { stdio: 'inherit', windowsHide: true });
  process.exit(0);
}
if (!existing.length) process.exitCode = 3;
else {
  assert.equal(existing.length, names.length, 'Incomplete Local LAN container set');
  const changed = [];
  for (const item of existing) {
    const bindings = Object.values(item.HostConfig.PortBindings ?? {}).flat();
    assert.ok(bindings.every(binding => expected.has(binding.HostPort)), 'Unexpected Local LAN port');
    if (bindings.some(binding => binding.HostIp !== '127.0.0.1')) changed.push(item);
  }
  if (changed.length) {
    const running = existing.filter(item => item.State.Running).map(item => item.Name.slice(1));
    if (running.length) execFileSync('docker.exe', ['stop', '--timeout', '25', ...running], { stdio: 'inherit', windowsHide: true });
    for (const item of changed) {
      const name = item.Name.slice(1);
      const backup = name + '_before-loopback';
      const endpoint = item.NetworkSettings.Networks[net];
      assert.ok(endpoint, 'Local LAN network membership is missing');
      for (const binding of Object.values(item.HostConfig.PortBindings).flat()) binding.HostIp = '127.0.0.1';
      await engine('POST', '/containers/' + item.Id + '/rename?name=' + encodeURIComponent(backup));
      let replacement;
      try {
        replacement = await engine('POST', '/containers/create?name=' + encodeURIComponent(name),
          { ...item.Config, HostConfig: item.HostConfig, NetworkingConfig: { EndpointsConfig: {
            [net]: { Aliases: endpoint.Aliases, DriverOpts: endpoint.DriverOpts },
          } } });
        const rebound = await engine('GET', '/containers/' + replacement.Id + '/json');
        const volumes = container => container.Mounts.map(mount => [mount.Type, mount.Name ?? mount.Source, mount.Destination].join('|')).sort();
        assert.deepEqual(volumes(rebound), volumes(item), 'Rebound container must reuse its original mounts');
        if (name === 'supabase_kong_' + project) copyKongConfig(backup, name);
        await engine('POST', '/containers/' + item.Id + '/update', { RestartPolicy: { Name: 'no' } });
      } catch (error) {
        if (replacement?.Id) await engine('DELETE', '/containers/' + replacement.Id);
        await engine('POST', '/containers/' + item.Id + '/rename?name=' + encodeURIComponent(name));
        throw error;
      }
      // Retain the stopped pre-change container definition. No volumes are removed.
    }
  }
  execFileSync('docker.exe', ['start', ...names], { stdio: 'ignore', windowsHide: true });
  console.log('Supabase containers started with explicit 127.0.0.1 mappings.');
}
