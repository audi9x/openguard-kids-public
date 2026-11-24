import { useEffect, useState } from 'react';

export function useBreakActive(breakUntil: string | null): boolean {
  const end = breakUntil ? Date.parse(breakUntil) : 0;
  const [expiredEnd, setExpiredEnd] = useState(0);
  const active = end !== expiredEnd && end > Date.now();

  useEffect(() => {
    if (!active) return;
    const timer = window.setTimeout(() => setExpiredEnd(end), Math.max(0, end - Date.now()));
    return () => window.clearTimeout(timer);
  }, [active, end]);

  return active;
}
