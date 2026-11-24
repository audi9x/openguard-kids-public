export type RequestKind = 'time' | 'app' | 'website';
export type RequestStatus = 'pending' | 'approved' | 'rejected';
export type ReportPeriod = 'today' | 'week' | 'month';
export interface AppRule {
  id: string; name: string; category: string; usedMinutes: number;
  processName?: string; sha256?: string;
  allowed: boolean; limitMinutes: number; scheduleEnabled: boolean;
  schedule: { start: string; end: string };
}
export interface WebsiteRule { id: string; hostname: string; enabled: boolean }
export interface WebsiteImportTarget { revision: number; childId?: string }
export interface WebsiteImportResult { added: number; revision: number; refreshed: boolean }
export interface RequestInput { kind: RequestKind; minutes?: number; appId?: string; website?: string; note?: string }
export interface DemoRequest extends RequestInput { id: string; status: RequestStatus; createdAt: string; decidedAt?: string; delivery?: 'queued' | 'failed'; deliveryError?: string }
export interface DemoNotification { id: string; title: string; message: string; createdAt: string; read: boolean }
export interface ActivityEntry { id: string; title: string; description: string; at: string; appId?: string; minutes?: number }
export interface ReportPoint { label: string; minutes: number }
export interface TimePolicy {
  weekdayMinutes: number;
  weekendMinutes: number;
  weeklySlots: boolean[][];
}
export type WebCategory = 'education' | 'entertainment' | 'social' | 'games' | 'age-restricted' | 'unclassified';
export interface WebPolicy {
  safeSearch: boolean;
  includeSubdomains: boolean;
  blockedCategories: WebCategory[];
  schoolDomains: string[];
  approvedDomains: string[];
  classification?: { hostname: string; category: WebCategory }[];
}
export interface PolicySettings {
  revision: number;
  time: TimePolicy;
  web: WebPolicy;
}
export interface PolicyAuditEntry {
  id: string;
  at: string;
  actor: string;
  summary: string;
  before: string;
  after: string;
  revision: number;
}
export interface DomainUsage { hostname: string; minutes: number; blocked: number; queries?: number }
export interface DemoState {
  version: 2;
  parent: { name: string; email: string; notificationsEnabled: boolean };
  child: { name: string; age: number };
  device: { name: string; online: boolean; locked: boolean; paused: boolean; breakUntil: string | null; usedMinutes: number; dailyLimitMinutes: number };
  apps: AppRule[];
  webFilter: { enabled: boolean; rules: WebsiteRule[] };
  requests: DemoRequest[];
  notifications: DemoNotification[];
  activity: ActivityEntry[];
  reports: Record<ReportPeriod, ReportPoint[]>;
  policy: PolicySettings;
  audit: PolicyAuditEntry[];
  domainUsage: DomainUsage[];
}
export interface ProfileInput { parentName: string; email: string; childName: string; age: number; deviceName: string; notificationsEnabled: boolean }
export interface DemoActions {
  updateApplication(id: string, patch: Partial<Pick<AppRule, 'allowed' | 'limitMinutes' | 'schedule' | 'scheduleEnabled'>>): void;
  setDailyLimit(minutes: number): void;
  setTimePolicy(policy: TimePolicy): void;
  setWebPolicy(policy: WebPolicy, revokedApprovals?: string[]): void;
  grantTime(minutes: 15 | 30): void;
  clearChildActivity(): void;
  setWebFilterEnabled(enabled: boolean): void;
  addWebsite(hostname: string): void;
  importWebsites(hostnames: string[], target: WebsiteImportTarget): WebsiteImportResult;
  updateWebsite(id: string, enabled: boolean): void;
  removeWebsite(id: string): void;
  submitRequest(input: RequestInput): string;
  decideRequest(id: string, decision: 'approved' | 'rejected'): void;
  setLocked(locked: boolean): void;
  setPaused(paused: boolean): void;
  startBreak(): void;
  endBreak(): void;
  saveProfile(input: ProfileInput): void;
  markNotificationsRead(): void;
  resetDemo(): void;
}
