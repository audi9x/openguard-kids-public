export function minutes(value: number): string {
  const n = Math.max(0, Math.round(value));
  return n >= 60 ? `${Math.floor(n / 60)} giờ${n % 60 ? ` ${n % 60} phút` : ''}` : `${n} phút`;
}
export function shortTime(value: string): string { return new Date(value).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' }); }
export function fullDate(value: string): string { return new Date(value).toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit' }); }
