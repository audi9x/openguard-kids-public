import { normalizeHostname } from '../state/store';
import type { Report } from '../live/types';
import type { DemoState } from '../state/types';

function uniqueHostnames(values: string[]): string[] {
  const domains = new Set<string>();
  for (const value of values) {
    try { domains.add(normalizeHostname(value)); } catch { /* Ignore malformed metadata. */ }
    if (domains.size === 5) break;
  }
  return [...domains];
}

export function blockedDomainsForDevice(report: Report | null, childId: string, deviceId: string): string[] {
  if (!report || report.child_id !== childId || !childId || !deviceId) return [];
  // Aggregate domains have no device identity; only these events prove the current device scope.
  return uniqueHostnames(report.events
    .filter(event => event.type === 'blocked_domain' && event.child_id === childId && event.device_id === deviceId && Number.isFinite(Date.parse(event.ts)))
    .sort((first, second) => Date.parse(second.ts) - Date.parse(first.ts))
    .map(event => event.subject));
}

export function blockedDomainsForDemo(state: DemoState): string[] {
  return uniqueHostnames(state.domainUsage.filter(domain => domain.blocked > 0).map(domain => domain.hostname));
}
