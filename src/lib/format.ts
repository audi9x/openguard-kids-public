export function minutes(value: number): string {
  const n = Math.max(0, Math.round(value));
  return n >= 60 ? `${Math.floor(n / 60)} giờ${n % 60 ? ` ${n % 60} phút` : ''}` : `${n} phút`;
}
export function usageDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  const wholeMinutes = Math.floor(total / 60);
  const remainder = total % 60;
  if (wholeMinutes === 0) return `${remainder} giây`;
  return `${minutes(wholeMinutes)}${remainder ? ` ${remainder} giây` : ''}`;
}
export function shortTime(value: string): string { return new Date(value).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' }); }
export function fullDate(value: string): string { return new Date(value).toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit' }); }
