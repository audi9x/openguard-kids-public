import type { AppRule, TimePolicy, WebPolicy } from '../state/types';

export interface Account { id: string; name: string; email: string; role: 'parent' | 'admin' }
export interface Session { user: Account; csrf_token: string }
export interface ChildRecord { id: string; name: string; age: number; deleted_at: string | null; purge_generation: number }
export interface DeviceRecord {
  id: string; child_id: string; name: string; last_seen: string | null; online: boolean;
  used_seconds: number; effective_limit_seconds: number | null; policy_version: number;
  desired_locked: boolean; locked: boolean; purge_generation: number; purge_acked_generation: number;
  runtime_status?: { dns?: string };
  runtime_status_at?: string | null;
}
export interface PolicyDocument {
  timezone: string; warningsMinutes: number[]; graceSeconds: number;
  offlineMaxDays: number; expiryMode: 'fail-open' | 'fail-closed'; time: TimePolicy;
  web: WebPolicy & { enabled: boolean; rules: { id?: string; hostname: string; enabled: boolean }[] };
  apps: (Omit<AppRule, 'usedMinutes'> & { processName?: string; sha256?: string })[];
}
export interface PolicyRecord { id: string; child_id: string; version: number; document: PolicyDocument; created_at: string }
export interface RequestRecord {
  id: string; child_id: string; device_id: string; kind: 'time' | 'app' | 'website';
  minutes?: number; app_id?: string; website?: string; note?: string;
  status: 'pending' | 'approved' | 'rejected'; created_at: string; decided_at?: string;
  delivery?: 'queued' | 'failed'; delivery_error?: string;
}
export interface CommandRecord {
  id: string; device_id: string; kind: 'lock' | 'unlock' | 'grant_time' | 'purge';
  payload: { minutes?: number; generation?: number };
  status: 'pending' | 'received' | 'executed' | 'failed';
  created_at: string; expires_at: string; result?: string | Record<string, unknown>;
}
export interface Family {
  parent: { id: string; name: string; email: string };
  children: ChildRecord[]; devices: DeviceRecord[]; policies: PolicyRecord[];
  requests: RequestRecord[]; commands: CommandRecord[];
  display_names_editable?: boolean;
}
export interface DisplayNames { parent_name: string; child_name: string; device_name: string }
export interface ActivityEvent {
  ts: string; device_id: string; child_id: string; type: string;
  subject: string; duration_sec: number; policy_id: string | null;
}
export interface Report {
  child_id: string; period: 'today' | 'week' | 'month'; total_seconds: number; blocked_count: number;
  chart: { label: string; seconds: number }[];
  apps: { name: string; seconds: number }[];
  domains: { hostname: string; queries: number; blocked: number; seconds?: number | null }[];
  events: ActivityEvent[];
}
export interface AuditRecord {
  id: string; child_id: string; actor_id: string; actor: string; at: string; ip: string;
  action: string; before: unknown; after: unknown; revision: number;
}
