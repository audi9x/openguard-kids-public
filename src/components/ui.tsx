import { useRef, useState, useSyncExternalStore, type HTMLAttributes, type ReactNode } from 'react';
import { GlassCard, LiquidBadge, LiquidButton, LiquidDialog, LiquidIconButton, useLiquidToast, type LiquidButtonProps } from '@liquefy-ui/react';
import { AppWindow, ArrowLeft, CheckCheck, ChevronLeft, ChevronRight, Globe2, Blocks, Calculator, Gamepad2, Instagram } from 'lucide-react';
import { activityIdentity } from '../lib/activity';
import { Link } from 'react-router-dom';

export function Button({ tone = 'primary', icon, className = '', children, ...props }: LiquidButtonProps & { tone?: 'primary' | 'soft' | 'quiet' | 'danger'; icon?: ReactNode }) {
  return <LiquidButton type="button" {...props} className={`og-button ${tone} ${className}`} iconBefore={icon}>{children}</LiquidButton>;
}

export function Panel({ glass = false, className = '', children, ...props }: HTMLAttributes<HTMLDivElement> & { glass?: boolean }) {
  return glass ? <GlassCard className={`panel glass-card ${className}`} interactive={false} radius={24} {...props}>{children}</GlassCard> : <section className={`panel ${className}`} {...props}>{children}</section>;
}

export function PageHeader({ title, description, eyebrow, action, back }: { title: string; description?: string; eyebrow?: string; action?: ReactNode; back?: string }) {
  return <header className="page-header"><div className="page-header-copy">{back && <Link className="back-link" to={back}><ArrowLeft size={15} />Quay lại</Link>}{eyebrow && <p className="eyebrow">{eyebrow}</p>}<h1>{title}</h1>{description && <p className="page-description">{description}</p>}</div>{action && <div className="page-header-action">{action}</div>}</header>;
}

export function EmptyState({ icon, title, description, action }: { icon?: ReactNode; title: string; description?: string; action?: ReactNode }) {
  return <div className="empty-state"><span className="empty-state-icon">{icon || <CheckCheck />}</span><h3>{title}</h3>{description && <p>{description}</p>}{action}</div>;
}

export function ConfirmDialog({ open, onOpenChange, title, description, onConfirm, confirmLabel = 'Xác nhận', danger = false }: { open: boolean; onOpenChange: (open: boolean) => void; title: string; description: string; onConfirm: () => void | Promise<void>; confirmLabel?: string; danger?: boolean }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const active = useRef(false);
  async function confirm() {
    if (active.current) return;
    active.current = true;
    setPending(true);
    setError('');
    try { await onConfirm(); onOpenChange(false); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Chưa hoàn tất thao tác. Vui lòng thử lại.'); }
    finally { active.current = false; setPending(false); }
  }
  return <LiquidDialog className="og-dialog confirm-dialog" open={open} onOpenChange={next => { if (!pending) { setError(''); onOpenChange(next); } }} title={title} description={description} closeLabel="Đóng">{error && <p role="alert" className="settings-form-error">{error}</p>}<div className="dialog-actions"><Button tone="quiet" disabled={pending} onClick={() => { setError(''); onOpenChange(false); }}>Hủy</Button><Button tone={danger ? 'danger' : 'primary'} disabled={pending} onClick={confirm}>{pending ? 'Đang xử lý…' : confirmLabel}</Button></div></LiquidDialog>;
}

export function useFeedback() {
  const { toast } = useLiquidToast();
  return (title: string, description?: string) => { toast({ title, description, severity: 'success', duration: 3200 }); };
}

const compactQuery = '(max-width: 1000px)';
function subscribeCompact(listener: () => void) {
  const query = window.matchMedia(compactQuery);
  query.addEventListener('change', listener);
  return () => query.removeEventListener('change', listener);
}
export function useCompact() { return useSyncExternalStore(subscribeCompact, () => window.matchMedia(compactQuery).matches, () => false); }

export function Pager({ page, total, onChange, pageSize = 3 }: { page: number; total: number; onChange: (page: number) => void; pageSize?: number }) {
  const count = Math.ceil(total / pageSize);
  if (count <= 1) return null;
  const current = Math.min(Math.max(page, 1), count);

  return (
    <nav className="pager" aria-label="Phân trang">
      <span aria-live="polite">Trang {current} / {count}</span>
      <div className="pager-actions">
        <LiquidIconButton className="pager-button" label="Trang trước" size="sm" disabled={current === 1} onClick={() => onChange(current - 1)}>
          <ChevronLeft aria-hidden="true" />
        </LiquidIconButton>
        <LiquidIconButton className="pager-button" label="Trang sau" size="sm" disabled={current === count} onClick={() => onChange(current + 1)}>
          <ChevronRight aria-hidden="true" />
        </LiquidIconButton>
      </div>
    </nav>
  );
}

export function AppMark({ id: subject, className = '' }: { id: string; className?: string }) {
  const identity = activityIdentity(subject).icon;
  const id = identity === 'generic' ? subject : identity;
  return <span className={`app-mark app-mark-${id.replace(/[^a-z0-9-]/gi, '')} ${className}`} aria-hidden="true">
    {id === 'chrome' ? <span className="chrome-symbol" />
      : id === 'word' ? 'W'
      : id === 'edge' ? 'e'
      : id === 'firefox' ? 'Fx'
      : id === 'coccoc' ? 'CC'
      : id === 'minecraft' ? <Blocks />
      : id === 'game' ? <Gamepad2 />
      : id === 'youtube' ? <span className="play-symbol" />
      : id === 'facebook' ? <b style={{ color: '#1877f2', fontSize: 25, fontFamily: 'Arial', lineHeight: 1 }}>f</b>
      : id === 'instagram' ? <Instagram color="#c13584" />
      : id === 'calculator' ? <Calculator />
      : id === 'app' || /\.exe$/i.test(id) ? <AppWindow />
      : <Globe2 />}
  </span>;
}

export function StatusBadge({ children, tone = 'success' }: { children: ReactNode; tone?: 'success' | 'neutral' | 'warning' }) {
  return <LiquidBadge className={`status-badge ${tone}`}><i />{children}</LiquidBadge>;
}
