import type { DemoState } from '../state/types';
import type { Report } from '../live/types';

const identities: Record<string, [string, string]> = {
  'chrome.exe': ['chrome', 'Google Chrome'], chrome: ['chrome', 'Google Chrome'],
  'msedge.exe': ['edge', 'Microsoft Edge'], 'microsoft edge': ['edge', 'Microsoft Edge'],
  'firefox.exe': ['firefox', 'Mozilla Firefox'], 'mozilla firefox': ['firefox', 'Mozilla Firefox'],
  'cốc cốc': ['coccoc', 'Cốc Cốc'],
  'winword.exe': ['word', 'Microsoft Word'], word: ['word', 'Microsoft Word'],
  'minecraft.exe': ['minecraft', 'Minecraft'], minecraft: ['minecraft', 'Minecraft'],
  'minecraftlauncher.exe': ['minecraft', 'Minecraft Launcher'],
  'robloxplayerbeta.exe': ['game', 'Roblox'], 'steam.exe': ['game', 'Steam'],
  'calculatorapp.exe': ['calculator', 'Calculator'], 'calc.exe': ['calculator', 'Calculator'], calculator: ['calculator', 'Calculator'],
  'facebook.com': ['facebook', 'Facebook'], 'youtube.com': ['youtube', 'YouTube'],
  'instagram.com': ['instagram', 'Instagram'],
};
export function activityIdentity(subject: string) {
  const key = subject.toLowerCase();
  const exact = identities[key];
  const domain = Object.keys(identities).find(root => root.endsWith('.com') && key.endsWith('.' + root));
  const [icon, name] = exact || (domain ? identities[domain] : ['generic', subject]);
  return { icon, name };
}

export function matchesAppSubject(subject: string, app: Pick<DemoState['apps'][number], 'name' | 'processName'>) {
  const name = subject.toLowerCase();
  return app.name.toLowerCase() === name || app.processName?.toLowerCase() === name;
}

export function reportApplications(report: Report, state: Pick<DemoState, 'apps'>) {
  return report.apps.map(app => {
    const rule = state.apps.find(rule => matchesAppSubject(app.name, rule));
    const executable = activityIdentity(rule?.processName || app.name);
    const identity = executable.icon === 'generic' && rule ? activityIdentity(rule.name) : executable;
    return { id: 'app:' + app.name, icon: identity.icon === 'generic' ? 'app' : identity.icon,
      name: rule?.name || identity.name, usedMinutes: app.seconds / 60 };
  }).sort((a, b) => b.usedMinutes - a.usedMinutes);
}

export function rankDnsDomains(domains: readonly { hostname: string; queries?: number; blocked: number }[]) {
  return [...domains].sort((a, b) => ((b.queries ?? 0) + b.blocked) - ((a.queries ?? 0) + a.blocked)).slice(0, 10);
}

export function dnsDomainCount({ queries, blocked }: { queries?: number; blocked: number }) {
  return queries == null ? `${blocked} lượt chặn` : `${queries} truy vấn được phép · ${blocked} lượt chặn`;
}
