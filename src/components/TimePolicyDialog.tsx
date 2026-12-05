import { useState, type FormEvent } from 'react';
import { LiquidDialog, LiquidTextField } from '@liquefy-ui/react';
import { Button, useFeedback } from './ui';
import { useFamily as useDemo } from '../live/FamilyProvider';
import './time-policy.css';

const days = ['Thứ Hai', 'Thứ Ba', 'Thứ Tư', 'Thứ Năm', 'Thứ Sáu', 'Thứ Bảy', 'Chủ nhật'];

function slotTime(slot: number) {
  return `${Math.floor(slot / 2).toString().padStart(2, '0')}:${slot % 2 ? '30' : '00'}`;
}

export function TimePolicyDialog({ onOpenChange }: { onOpenChange: (open: boolean) => void }) {
  const { state, actions, mode, busy, connection } = useDemo();
  const feedback = useFeedback();
  const childId = connection?.loaded?.child?.id;
  const [initial] = useState(() => ({ childId, time: state.policy.time }));
  const [draft, setDraft] = useState(() => ({
    weekdayMinutes: String(state.policy.time.weekdayMinutes ?? ''),
    weekendMinutes: String(state.policy.time.weekendMinutes ?? ''),
    weeklySlots: state.policy.time.weeklySlots.map(slots => [...slots]),
  }));
  const [day, setDay] = useState(0);
  const [error, setError] = useState('');
  const slots = draft.weeklySlots[day];
  const allowedMinutes = slots.filter(Boolean).length * 30;

  function setQuota(field: 'weekdayMinutes' | 'weekendMinutes', value: string) {
    setDraft(current => ({ ...current, [field]: value }));
    setError('');
  }

  function setDaySlots(allowed: boolean) {
    setDraft(current => ({
      ...current,
      weeklySlots: current.weeklySlots.map((values, index) => index === day ? values.map(() => allowed) : values),
    }));
  }

  function toggleSlot(slot: number) {
    setDraft(current => ({
      ...current,
      weeklySlots: current.weeklySlots.map((values, index) => index === day ? values.map((allowed, index) => index === slot ? !allowed : allowed) : values),
    }));
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (childId !== initial.childId || JSON.stringify(state.policy.time) !== JSON.stringify(initial.time)) {
      setError('Hồ sơ hoặc lịch tuần đã thay đổi. Hãy đóng và mở lại lịch để xem bản mới nhất.');
      return;
    }
    const weekdayMinutes = Number(draft.weekdayMinutes);
    const weekendMinutes = Number(draft.weekendMinutes);
    if ([weekdayMinutes, weekendMinutes].some(value => !Number.isInteger(value) || value < 1 || value > 480)) {
      setError('Hạn mức ngày thường và cuối tuần cần từ 1 đến 480 phút.');
      return;
    }
    try {
      await actions.setTimePolicy({ weekdayMinutes, weekendMinutes, weeklySlots: draft.weeklySlots });
      feedback('Đã lưu lịch tuần', mode === 'live' ? 'Đang chờ Agent đồng bộ chính sách.' : 'Cấu hình được lưu trong dữ liệu demo.');
      onOpenChange(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Chưa thể lưu lịch tuần. Vui lòng thử lại.');
    }
  }

  return <LiquidDialog className="og-dialog time-policy-dialog" open onOpenChange={onOpenChange} title="Lịch sử dụng trong tuần" description="Mỗi ô là 30 phút. Hạn mức ngày và khung giờ được áp dụng cùng nhau." closeLabel="Đóng lịch tuần">
    <form className="time-policy-form" onSubmit={save} noValidate>
      <div className="time-policy-quotas">
        <LiquidTextField label="Ngày thường (phút)" type="number" min={1} max={480} step={1} required value={draft.weekdayMinutes} onChange={event => setQuota('weekdayMinutes', event.currentTarget.value)} />
        <LiquidTextField label="Cuối tuần (phút)" type="number" min={1} max={480} step={1} required value={draft.weekendMinutes} onChange={event => setQuota('weekendMinutes', event.currentTarget.value)} />
      </div>
      <div className="time-policy-day-tools">
        <label className="time-policy-day"><span>Ngày trong tuần</span><select aria-label="Ngày trong tuần" value={day} onChange={event => setDay(Number(event.currentTarget.value))}>{days.map((name, index) => <option key={name} value={index}>{name}</option>)}</select></label>
        <div className="time-policy-bulk"><Button tone="quiet" size="sm" onClick={() => setDaySlots(true)}>Cho phép cả ngày</Button><Button tone="quiet" size="sm" onClick={() => setDaySlots(false)}>Nghỉ cả ngày</Button></div>
      </div>
      <fieldset className="time-policy-schedule">
        <legend>{days[day]} · {allowedMinutes / 60} giờ trong khung cho phép</legend>
        <div className="time-policy-slots">{slots.map((allowed, slot) => <button type="button" key={slot} className={allowed ? 'time-policy-slot allowed' : 'time-policy-slot'} aria-pressed={allowed} aria-label={`${days[day]} ${slotTime(slot)} đến ${slotTime(slot + 1)}`} title={`${slotTime(slot)} – ${slotTime(slot + 1)} · ${allowed ? 'Cho phép' : 'Nghỉ'}`} onClick={() => toggleSlot(slot)}>{slotTime(slot)}</button>)}</div>
      </fieldset>
      <div className="time-policy-legend"><span><i />Cho phép</span><span><i />Nghỉ</span><span>7 ngày × 48 ô</span></div>
      <p className="time-policy-notice">Cảnh báo trước 10, 5 và 1 phút. Con có 60 giây ân hạn để lưu bài khi hết giờ.</p>
      <p className="time-policy-demo">{mode === 'demo' ? 'Bản demo chỉ lưu cấu hình. Agent sẽ thực hiện cảnh báo và khóa máy khi được tích hợp.' : 'Agent áp dụng chính sách khi đã xác minh và đồng bộ phiên bản mới.'}</p>
      {error && <p className="settings-form-error" role="alert">{error}</p>}
      <div className="dialog-actions"><Button tone="quiet" onClick={() => onOpenChange(false)}>Hủy</Button><Button type="submit" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu lịch tuần'}</Button></div>
    </form>
  </LiquidDialog>;
}
