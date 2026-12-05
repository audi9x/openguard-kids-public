import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { LiquidSwitch, LiquidTab, LiquidTabList, LiquidTabPanel, LiquidTabs, LiquidTextField } from '@liquefy-ui/react';
import { ExternalLink, RotateCcw, Save, Settings2, UserRound, UsersRound } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Button, ConfirmDialog, PageHeader, Panel, useCompact, useFeedback } from '../components/ui';
import { useDemo } from '../state/store';
import type { ProfileInput } from '../state/types';
import { PrivacyDialog } from '../components/PrivacyDialog';
import { useFamilyConnection } from '../live/FamilyProvider';
import LiveProfile from '../live/LiveProfile';
import './settings-pages.css';

type ProfileDraft = Omit<ProfileInput, 'age'> & { age: string };
type UpdateProfile = <Key extends keyof ProfileDraft>(key: Key, value: ProfileDraft[Key]) => void;
function ParentFields({ draft, update }: { draft: ProfileDraft; update: UpdateProfile }) {
  return <div className="settings-profile-fields"><LiquidTextField label="Tên phụ huynh" autoComplete="name" required minLength={2} maxLength={50} value={draft.parentName} onChange={event => update('parentName', event.currentTarget.value)} /><LiquidTextField label="Email" type="email" autoComplete="email" required maxLength={100} value={draft.email} onChange={event => update('email', event.currentTarget.value)} /></div>;
}
function ChildFields({ draft, update }: { draft: ProfileDraft; update: UpdateProfile }) {
  return <div className="settings-profile-fields"><LiquidTextField label="Tên của con" required minLength={2} maxLength={30} value={draft.childName} onChange={event => update('childName', event.currentTarget.value)} /><LiquidTextField label="Độ tuổi" type="number" min={3} max={18} step={1} required value={draft.age} onChange={event => update('age', event.currentTarget.value)} /><LiquidTextField label="Thiết bị liên kết" required minLength={2} maxLength={40} value={draft.deviceName} onChange={event => update('deviceName', event.currentTarget.value)} /></div>;
}

export default function Profile() {
  const connection = useFamilyConnection();
  return connection.mode === 'live' ? <LiveProfile /> : <DemoProfile />;
}

function DemoProfile() {
  const { state, actions } = useDemo();
  const compact = useCompact();
  const feedback = useFeedback();
  const source = useMemo<ProfileDraft>(() => ({ parentName: state.parent.name, email: state.parent.email, childName: state.child.name, age: String(state.child.age), deviceName: state.device.name, notificationsEnabled: state.parent.notificationsEnabled }), [state.parent.name, state.parent.email, state.parent.notificationsEnabled, state.child.name, state.child.age, state.device.name]);
  const [draft, setDraft] = useState<ProfileDraft>(source);
  const [section, setSection] = useState('parent');
  const [error, setError] = useState('');
  const [resetOpen, setResetOpen] = useState(false);
  const [privacyOpen, setPrivacyOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  useEffect(() => { setDraft(source); }, [source]);
  const dirty = JSON.stringify(draft) !== JSON.stringify(source);
  const update: UpdateProfile = (key, value) => { setDraft(current => ({ ...current, [key]: value })); setError(''); };

  function save(event: FormEvent) {
    event.preventDefault();
    if (draft.parentName.trim().length < 2 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(draft.email.trim())) { setSection('parent'); setError('Tên phụ huynh cần ít nhất 2 ký tự và email phải hợp lệ.'); return; }
    const age = Number(draft.age);
    if (draft.childName.trim().length < 2 || draft.deviceName.trim().length < 2 || draft.deviceName.trim().length > 40 || !Number.isInteger(age) || age < 3 || age > 18) { setSection('child'); setError('Nhập tên và thiết bị từ 2 ký tự; độ tuổi của con từ 3 đến 18.'); return; }
    try {
      actions.saveProfile({ ...draft, age, parentName: draft.parentName.trim(), childName: draft.childName.trim(), deviceName: draft.deviceName.trim(), email: draft.email.trim() });
      setError('');
      feedback('Đã lưu hồ sơ gia đình', 'Thông tin được cập nhật trên giao diện phụ huynh và trẻ.');
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa thể lưu hồ sơ. Vui lòng thử lại.'); }
  }

  const parentPanel = <Panel className="profile-detail-panel"><div className="settings-panel-heading"><div><h2><UserRound size={17} />Thông tin phụ huynh</h2><p>Người đồng hành cùng con mỗi ngày.</p></div></div><ParentFields draft={draft} update={update} /></Panel>;
  const childPanel = <Panel className="profile-detail-panel"><div className="settings-panel-heading"><div><h2><UsersRound size={17} />Hồ sơ của con</h2><p>Thông tin cơ bản và thiết bị được liên kết.</p></div></div><ChildFields draft={draft} update={update} /></Panel>;
  const settingsPanel = <Panel className="profile-settings-panel">
    <div className="settings-toggle-row">
      <div><strong>Thông báo từ con</strong><p>Nhận cập nhật và kết quả yêu cầu trong bản demo.</p></div>
      <LiquidSwitch label="Nhận thông báo từ con" checked={draft.notificationsEnabled} onCheckedChange={enabled => update('notificationsEnabled', enabled)} />
    </div>
    <div className="profile-demo-actions profile-requirements-actions">
      <Link className="settings-inline-link" to="/child" target="_blank" rel="noreferrer"><ExternalLink size={16} />Mở giao diện của con</Link>
      <Button tone="danger" size="sm" icon={<RotateCcw size={15} />} onClick={() => setResetOpen(true)}>Đặt lại dữ liệu demo</Button>
      <Button tone="quiet" size="sm" onClick={() => setPrivacyOpen(true)}>Quyền riêng tư</Button>
      <Button tone="danger" size="sm" onClick={() => setDeleteOpen(true)}>Xóa dữ liệu hoạt động demo</Button>
    </div>
  </Panel>;

  return <div className="page settings-page profile-page">
    <PageHeader title={compact ? 'Cài đặt' : 'Hồ sơ gia đình'} eyebrow="Gia đình của bạn" description="Một nơi nhỏ để chăm sóc những thông tin quan trọng." />
    <form className="settings-profile-form" onSubmit={save} onInvalid={() => setError('Vui lòng kiểm tra các trường thông tin được đánh dấu.')}>
      {compact ? <LiquidTabs className="profile-mobile-tabs" value={section} onValueChange={setSection}><LiquidTabList label="Nhóm cài đặt"><LiquidTab value="parent" icon={<UserRound size={15} />}>Phụ huynh</LiquidTab><LiquidTab value="child" icon={<UsersRound size={15} />}>Hồ sơ trẻ</LiquidTab><LiquidTab value="settings" icon={<Settings2 size={15} />}>Cài đặt</LiquidTab></LiquidTabList><LiquidTabPanel value="parent">{parentPanel}</LiquidTabPanel><LiquidTabPanel value="child">{childPanel}</LiquidTabPanel><LiquidTabPanel value="settings">{settingsPanel}</LiquidTabPanel></LiquidTabs> : <><div className="profile-fields-grid">{parentPanel}{childPanel}</div>{settingsPanel}</>}
      {error && <p className="settings-form-error" role="alert">{error}</p>}
      <footer className="profile-save-actions"><span>{dirty ? 'Bạn có thay đổi chưa lưu.' : 'Thông tin của gia đình đã được lưu.'}</span><div><Button tone="quiet" disabled={!dirty} onClick={() => { setDraft(source); setError(''); }}>Hủy thay đổi</Button><Button type="submit" disabled={!dirty} icon={<Save size={16} />}>Lưu hồ sơ</Button></div></footer>
    </form>
    <ConfirmDialog open={resetOpen} onOpenChange={setResetOpen} title="Đặt lại dữ liệu demo?" description="Hồ sơ, giới hạn, yêu cầu và quy tắc sẽ trở về dữ liệu mẫu ban đầu. Thay đổi hiện tại sẽ bị xóa." confirmLabel="Đặt lại dữ liệu" danger onConfirm={() => { setDraft(source); actions.resetDemo(); setError(''); feedback('Đã đặt lại dữ liệu demo'); }} />
    <PrivacyDialog open={privacyOpen} onClose={() => setPrivacyOpen(false)} />
    <ConfirmDialog open={deleteOpen} onOpenChange={setDeleteOpen} title="Xóa dữ liệu hoạt động demo?" description="Xóa báo cáo, lượt chặn mẫu, yêu cầu, thông báo và thời lượng trong trình duyệt này. Hồ sơ và quy tắc vẫn được lưu. Máy Windows chưa được kết nối." confirmLabel="Xóa hoạt động demo" danger onConfirm={() => { actions.clearChildActivity(); feedback('Đã xóa dữ liệu hoạt động demo'); }} />
  </div>;
}
