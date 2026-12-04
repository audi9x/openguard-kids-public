import { activityIdentity } from '../lib/activity';
import { useState, type FormEvent } from 'react';
import { LiquidDialog, LiquidSlider, LiquidSwitch, LiquidTextField } from '@liquefy-ui/react';
import { CalendarDays, Clock3, LayoutGrid, Pencil, ShieldCheck } from 'lucide-react';
import { TimePolicyDialog } from '../components/TimePolicyDialog';
import { AppMark, Button, EmptyState, PageHeader, Pager, Panel, useCompact, useFeedback } from '../components/ui';
import { useFamily as useDemo } from '../live/FamilyProvider';
import type { AppRule } from '../state/types';
import { minutes } from '../lib/format';
import './settings-pages.css';

interface RuleDraft { limitMinutes: string; scheduleEnabled: boolean; start: string; end: string; name: string; processName: string; sha256: string }

export default function Apps() {
  const { state, actions, mode, busy, connection } = useDemo();
  const compact = useCompact();
  const feedback = useFeedback();
  const pageSize = compact ? 3 : 6;
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<AppRule | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [timePolicyOpen, setTimePolicyOpen] = useState(false);
  const [draft, setDraft] = useState<RuleDraft>({ limitMinutes: '60', scheduleEnabled: false, start: '08:00', end: '20:00', name: '', processName: '', sha256: '' });
  const [error, setError] = useState('');
  const currentPage = Math.min(page, Math.max(1, Math.ceil(state.apps.length / pageSize)));
  const applications = state.apps.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  function updateField<K extends keyof RuleDraft>(field: K, value: RuleDraft[K]) {
    setDraft(current => ({ ...current, [field]: value }));
    setError('');
  }

  function openEditor(app: AppRule) {
    setDraft({ limitMinutes: String(app.limitMinutes), scheduleEnabled: app.scheduleEnabled, start: app.schedule.start, end: app.schedule.end, name: app.name, processName: app.processName || '', sha256: app.sha256 || '' });
    setError('');
    setEditing(app);
    setEditOpen(true);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || (!editing && mode === 'demo')) return;
    const limitMinutes = Number(draft.limitMinutes);
    if (!Number.isInteger(limitMinutes) || limitMinutes < 15 || limitMinutes > 480) {
      setError('Giới hạn cần nằm trong khoảng 15 đến 480 phút.');
      return;
    }
    const validSchedule = /^([01]\d|2[0-3]):[0-5]\d$/.test(draft.start) && /^([01]\d|2[0-3]):[0-5]\d$/.test(draft.end) && draft.start < draft.end;
    if (draft.scheduleEnabled && !validSchedule) {
      setError('Giờ kết thúc cần sau giờ bắt đầu trong cùng ngày.');
      return;
    }
    if (mode === 'live' && (draft.name.trim().length < 2 || !/^[^\\/:*?"<>|]+\.exe$/i.test(draft.processName.trim()) || !/^[a-f\d]{64}$/i.test(draft.sha256.trim()))) {
      setError('Nhập tên, tên tệp .exe và mã SHA-256 gồm 64 ký tự hex.');
      return;
    }
    try {
      if (mode === 'live' && connection) {
        await connection.saveApplication({
          id: editing?.id || crypto.randomUUID(), name: draft.name.trim(), category: editing?.category || 'Chưa phân loại',
          processName: draft.processName.trim(), sha256: draft.sha256.trim().toLowerCase(),
          allowed: editing?.allowed ?? false, limitMinutes,
          scheduleEnabled: draft.scheduleEnabled,
          schedule: validSchedule ? { start: draft.start, end: draft.end } : editing?.schedule ?? { start: '08:00', end: '20:00' },
        });
      } else if (editing) {
        await actions.updateApplication(editing.id, { limitMinutes, scheduleEnabled: draft.scheduleEnabled, ...(draft.scheduleEnabled ? { schedule: { start: draft.start, end: draft.end } } : {}) });
      }
      feedback('Đã lưu quy tắc ứng dụng', mode === 'live' ? 'Đang chờ Agent đồng bộ chính sách.' : editing?.name);
      setEditOpen(false);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa thể lưu quy tắc. Vui lòng thử lại.'); }
  }

  async function toggle(app: AppRule, allowed: boolean) {
    setError('');
    try { await actions.updateApplication(app.id, { allowed }); feedback(mode === 'live' ? 'Đã lưu chính sách' : allowed ? 'Đã cho phép ứng dụng' : 'Đã chặn ứng dụng', mode === 'live' ? 'Đang chờ Agent xác nhận áp dụng.' : app.name); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa lưu được quy tắc.'); }
  }

  return <div className="page settings-page apps-page">
    <PageHeader title="Ứng dụng & Khung giờ" eyebrow="Thói quen số" description={`Cân bằng việc học và giải trí của ${state.child.name}.`} back={compact ? '/parent/device' : undefined} action={<div className="live-header-actions">{mode === 'live' && <Button tone="quiet" disabled={busy} onClick={() => { setEditing(null); setDraft({ name: '', processName: '', sha256: '', limitMinutes: '60', scheduleEnabled: false, start: '08:00', end: '20:00' }); setError(''); setEditOpen(true); }}>Thêm ứng dụng</Button>}<Button tone="quiet" icon={<CalendarDays size={16} />} onClick={() => setTimePolicyOpen(true)}>Lịch tuần</Button></div>} />
    {error && !editOpen && <p role="alert" className="settings-form-error">{error}</p>}
    <Panel className="settings-list-panel apps-list-panel">
      <div className="settings-panel-heading"><div><h2>Ứng dụng trên thiết bị</h2><p>{state.apps.filter(app => app.allowed).length} / {state.apps.length} ứng dụng được phép sử dụng</p></div><span className="settings-count"><LayoutGrid size={16} />{state.apps.length}</span></div>
      {applications.length ? <div className="managed-apps-list">{applications.map(app => <article className="managed-app" key={app.id}>
        <div className="managed-app-identity"><AppMark id={app.processName || app.name} /><div><h3>{activityIdentity(app.name).name}</h3><p>{app.category}<span className="app-mobile-permission"> · {app.allowed ? 'Được phép' : 'Đã chặn'}</span></p></div></div>
        <div className="managed-app-limit"><strong><Clock3 size={14} />{minutes(app.limitMinutes)} / ngày</strong><span>Đã dùng {minutes(app.usedMinutes)} · {app.scheduleEnabled ? `${app.schedule.start} – ${app.schedule.end}` : 'Không giới hạn khung giờ'}</span></div>
        <div className="managed-app-controls"><span className={`rule-state ${app.allowed ? 'enabled' : ''}`}>{app.allowed ? 'Được phép' : 'Đã chặn'}</span><LiquidSwitch checked={app.allowed} disabled={busy} label={`Cho phép ${app.name}`} onCheckedChange={allowed => { void toggle(app, allowed); }} /><Button tone="quiet" size="sm" disabled={busy} className="settings-edit-button" icon={<Pencil size={15} />} aria-label={`Chỉnh sửa ${app.name}`} onClick={() => openEditor(app)}><span>Chỉnh sửa</span></Button></div>
      </article>)}</div> : <EmptyState icon={<LayoutGrid />} title="Chưa có ứng dụng" description="Danh sách ứng dụng của thiết bị sẽ xuất hiện tại đây." />}
      <Pager page={currentPage} total={state.apps.length} pageSize={pageSize} onChange={setPage} />
    </Panel>
    <p className="settings-footnote"><ShieldCheck size={15} />{mode === 'live' ? 'Chính sách chỉ có hiệu lực trên thiết bị sau khi Agent đồng bộ.' : 'Quy tắc được áp dụng trên dữ liệu demo của thiết bị.'}</p>
    {timePolicyOpen && <TimePolicyDialog onOpenChange={setTimePolicyOpen} />}
    <LiquidDialog className="og-dialog settings-edit-dialog apps-rule-dialog" title={`Thiết lập ${editing?.name ?? 'ứng dụng'}`} description="Chọn giới hạn vừa đủ cho một ngày cân bằng." open={editOpen} onOpenChange={setEditOpen} closeLabel="Đóng">
      <form className="settings-dialog-form" onSubmit={save} onInvalid={() => setError('Vui lòng kiểm tra các giá trị đã nhập.')}>
        {mode === 'live' && <><LiquidTextField label="Tên ứng dụng" required value={draft.name} onChange={event => updateField('name', event.currentTarget.value)} /><LiquidTextField label="Tên tệp thực thi" required placeholder="notepad.exe" value={draft.processName} onChange={event => updateField('processName', event.currentTarget.value)} /><LiquidTextField label="SHA-256 tệp thực thi" required minLength={64} maxLength={64} value={draft.sha256} onChange={event => updateField('sha256', event.currentTarget.value)} hint="Lấy mã băm trên máy lab của con. Agent đối chiếu mã băm kể cả khi tệp được đổi tên." /></>}
        <div className="settings-limit-preview"><span>Giới hạn mỗi ngày</span><strong>{draft.limitMinutes ? minutes(Number(draft.limitMinutes)) : '—'}</strong></div>
        <LiquidSlider label="Giới hạn thời gian ứng dụng" min={15} max={480} step={15} value={Math.min(480, Math.max(15, Number(draft.limitMinutes) || 15))} onValueChange={value => updateField('limitMinutes', String(value))} />
        <LiquidTextField label="Số phút mỗi ngày" type="number" min={15} max={480} step={1} required value={draft.limitMinutes} onChange={event => updateField('limitMinutes', event.currentTarget.value)} />
        <div className="settings-toggle-row"><div><strong>Áp dụng khung giờ</strong><p>Chỉ sử dụng ứng dụng trong giờ đã chọn.</p></div><LiquidSwitch label="Áp dụng khung giờ" checked={draft.scheduleEnabled} onCheckedChange={scheduleEnabled => setDraft(current => ({ ...current, scheduleEnabled }))} /></div>
        <div className="settings-time-fields"><LiquidTextField label="Bắt đầu" type="time" value={draft.start} disabled={!draft.scheduleEnabled} required={draft.scheduleEnabled} onChange={event => updateField('start', event.currentTarget.value)} /><LiquidTextField label="Kết thúc" type="time" value={draft.end} disabled={!draft.scheduleEnabled} required={draft.scheduleEnabled} onChange={event => updateField('end', event.currentTarget.value)} /></div>
        {error && <p className="settings-form-error" role="alert">{error}</p>}
        <div className="dialog-actions"><Button tone="quiet" disabled={busy} onClick={() => setEditOpen(false)}>Hủy</Button><Button type="submit" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu thay đổi'}</Button></div>
      </form>
    </LiquidDialog>
  </div>;
}
