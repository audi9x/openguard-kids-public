import type { DemoState } from './types';
import { BASE_CLASSIFICATION } from '../lib/website-catalog';

/** Fresh objects on every reset; no page owns a private copy of the demo data. */
export function createSeedState(): DemoState {
  return {
    version: 2,
    policy: {
      revision: 1,
      time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({ length: 7 }, () => Array.from({ length: 48 }, (_, slot) => slot >= 16 && slot < 40)) },
      web: { safeSearch: true, includeSubdomains: true, blockedCategories: ['social', 'games', 'age-restricted', 'unclassified'], schoolDomains: [], approvedDomains: [], classification: BASE_CLASSIFICATION.map(entry => ({ ...entry })) },
    },
    audit: [],
    domainUsage: [
      { hostname: 'wikipedia.org', minutes: 12, blocked: 0 },
      { hostname: 'khanacademy.org', minutes: 8, blocked: 0 },
      { hostname: 'example.com', minutes: 0, blocked: 2 },
    ],
    parent: { name: 'Minh', email: 'minh.nguyen@example.com', notificationsEnabled: true },
    child: { name: 'An', age: 10 },
    device: { name: 'An-PC', online: true, locked: false, paused: false, breakUntil: null, usedMinutes: 75, dailyLimitMinutes: 120 },
    apps: [
      { id: 'chrome', name: 'Google Chrome', category: 'Trình duyệt', usedMinutes: 30, allowed: true, limitMinutes: 90, scheduleEnabled: false, schedule: { start: '08:00', end: '20:00' } },
      { id: 'word', name: 'Microsoft Word', category: 'Học tập', usedMinutes: 20, allowed: true, limitMinutes: 120, scheduleEnabled: false, schedule: { start: '08:00', end: '20:00' } },
      { id: 'minecraft', name: 'Minecraft', category: 'Trò chơi', usedMinutes: 15, allowed: false, limitMinutes: 45, scheduleEnabled: true, schedule: { start: '17:00', end: '19:00' } },
      { id: 'youtube', name: 'YouTube', category: 'Giải trí', usedMinutes: 10, allowed: false, limitMinutes: 30, scheduleEnabled: true, schedule: { start: '17:00', end: '18:00' } },
      { id: 'calculator', name: 'Calculator', category: 'Tiện ích', usedMinutes: 0, allowed: true, limitMinutes: 60, scheduleEnabled: false, schedule: { start: '08:00', end: '20:00' } },
      { id: 'paint', name: 'Paint', category: 'Sáng tạo', usedMinutes: 0, allowed: true, limitMinutes: 60, scheduleEnabled: false, schedule: { start: '08:00', end: '20:00' } },
    ],
    webFilter: {
      enabled: true,
      rules: [
        { id: 'web-tiktok', hostname: 'tiktok.com', enabled: true },
        { id: 'web-roblox', hostname: 'roblox.com', enabled: true },
        { id: 'web-crazygames', hostname: 'crazygames.com', enabled: true },
      ],
    },
    requests: [
      { id: 'request-time-15', kind: 'time', minutes: 15, note: 'Con muốn hoàn thành bài tập hôm nay.', status: 'pending', createdAt: '2026-11-09T09:25:00+07:00' },
      { id: 'request-youtube', kind: 'app', appId: 'youtube', note: 'Con muốn xem video hướng dẫn vẽ.', status: 'pending', createdAt: '2026-11-09T09:15:00+07:00' },
      { id: 'request-website', kind: 'website', website: 'crazygames.com', note: 'Con xin chơi một trò chơi ngắn.', status: 'pending', createdAt: '2026-11-09T09:05:00+07:00' },
    ],
    notifications: [
      { id: 'notification-time', title: 'Còn 45 phút hôm nay', message: 'Con đã dùng 1 giờ 15 phút. Con có thể gửi yêu cầu nếu cần thêm thời gian.', createdAt: '2026-11-09T09:20:00+07:00', read: false },
      { id: 'notification-welcome', title: 'Một ngày học tập thật vui', message: 'Hôm nay con có 2 giờ sử dụng máy tính. Nhớ dành thời gian nghỉ ngơi nhé!', createdAt: '2026-11-09T08:00:00+07:00', read: true },
    ],
    activity: [
      { id: 'activity-word', title: 'Học tập với Microsoft Word', description: 'An đã làm bài tập và soạn thảo văn bản.', at: '2026-11-09T09:20:00+07:00', appId: 'word', minutes: 20 },
      { id: 'activity-chrome', title: 'Sử dụng Google Chrome', description: 'Tra cứu tài liệu và truy cập các trang học tập.', at: '2026-11-09T08:50:00+07:00', appId: 'chrome', minutes: 30 },
      { id: 'activity-minecraft', title: 'Sáng tạo trong Minecraft', description: 'Đã kết thúc phiên chơi theo thời gian được cho phép.', at: '2026-11-09T08:20:00+07:00', appId: 'minecraft', minutes: 15 },
      { id: 'activity-youtube', title: 'Xem video trên YouTube', description: 'Video hướng dẫn học tập và sáng tạo.', at: '2026-11-09T08:05:00+07:00', appId: 'youtube', minutes: 10 },
    ],
    reports: {
      today: [{ label: '08h', minutes: 20 }, { label: '09h', minutes: 30 }, { label: '10h', minutes: 25 }, { label: '11h', minutes: 0 }, { label: '12h', minutes: 0 }, { label: '13h', minutes: 0 }],
      week: [{ label: 'T2', minutes: 75 }, { label: 'T3', minutes: 98 }, { label: 'T4', minutes: 105 }, { label: 'T5', minutes: 84 }, { label: 'T6', minutes: 112 }, { label: 'T7', minutes: 90 }, { label: 'CN', minutes: 66 }],
      month: [{ label: 'Tuần 1', minutes: 520 }, { label: 'Tuần 2', minutes: 605 }, { label: 'Tuần 3', minutes: 490 }, { label: 'Tuần 4', minutes: 630 }],
    },
  };
}
