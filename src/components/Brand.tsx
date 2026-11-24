import { ShieldCheck } from 'lucide-react';
export default function Brand({ compact = false }: { compact?: boolean }) {
  return <span className={`brand ${compact ? 'compact' : ''}`}><span className="brand-symbol"><ShieldCheck size={23} strokeWidth={1.6} /></span><span>OpenGuard <b>Kids</b></span></span>;
}
