import { useEffect, useState, type FormEvent } from 'react';
import { LiquidDialog, LiquidTextField } from '@liquefy-ui/react';
import { Navigate, useNavigate } from 'react-router-dom';
import { Button, ConfirmDialog, Panel, useFeedback } from '../components/ui';
import { useFamilyConnection } from './FamilyProvider';
import type { DeviceRecord, DisplayNames } from './types';
import AgentDownload from './AgentDownload';
import './live.css';

function purgeState(devices: DeviceRecord[]) {
  return devices.some(device => device.purge_acked_generation < device.purge_generation);
}

export function FamilyManager({ onClose }: { onClose?: () => void }) {
  const connection = useFamilyConnection();
  const navigate = useNavigate();
  const feedback = useFeedback();
  const [name, setName] = useState('');
  const [age, setAge] = useState('10');
  const [deviceName, setDeviceName] = useState('');
  const [enrollment, setEnrollment] = useState<{ code: string; expires_at: string } | null>(null);
  const [now, setNow] = useState(Date.now);
  const [error, setError] = useState('');
  const [creationId, setCreationId] = useState(() => crypto.randomUUID());
  const [revoking, setRevoking] = useState<DeviceRecord | null>(null);
  const [rename, setRename] = useState<{ names: DisplayNames; childId: string; deviceId: string } | null>(null);
  const family = connection.loaded?.family;
  const child = connection.loaded?.child;
  const selectedDevice = connection.loaded?.device;
  const children = family?.children.filter(value => !value.deleted_at) ?? [];
  const devices = family?.devices.filter(value => value.child_id === child?.id) ?? [];
  const expired = enrollment ? Date.parse(enrollment.expires_at) <= now : false;
  useEffect(() => {
    if (!enrollment) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [enrollment]);

  async function create(event: FormEvent) {
    event.preventDefault();
    setError('');
    try { await connection.createChild(name.trim(), Number(age), creationId); setCreationId(crypto.randomUUID()); setName(''); setEnrollment(null); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Chưa tạo được hồ sơ.'); }
  }
  async function enroll(event: FormEvent) {
    event.preventDefault();
    if (!child) return;
    setError('');
    try {
      const result = await connection.enroll(child.id, deviceName.trim());
      setEnrollment(result);
      setNow(Date.now());
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Chưa tạo được mã ghép.'); }
  }
  async function select(childId: string, deviceId?: string) {
    setError('');
    setRename(null);
    try { await connection.select(childId, deviceId); setEnrollment(null); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Chưa đổi được hồ sơ.'); }
  }
  function openRename() {
    if (!family?.display_names_editable || !child || !selectedDevice) return;
    setError('');
    setRename({ childId: child.id, deviceId: selectedDevice.id, names: {
      parent_name: family.parent.name, child_name: child.name, device_name: selectedDevice.name,
    } });
  }
  function editName(field: keyof DisplayNames, value: string) {
    setRename(draft => draft && { ...draft, names: { ...draft.names, [field]: value } });
  }
  async function saveNames(event: FormEvent) {
    event.preventDefault();
    if (!rename || connection.busy) return;
    setError('');
    try {
      await connection.renameDisplayNames(rename.names, rename.childId, rename.deviceId);
      setRename(null);
      feedback('Đã lưu tên hiển thị');
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Chưa lưu được tên hiển thị.'); }
  }
  async function signOut() {
    try { await connection.logout(); navigate('/login', { replace: true }); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Chưa đăng xuất được.'); }
  }

  return <div className="family-manager">
    <p className="live-muted">{connection.account?.email}</p>
    {children.length > 0 && <div className="family-context-fields">
      <label><span>Hồ sơ đang xem</span><select aria-label="Hồ sơ đang xem" disabled={connection.busy} value={child?.id || ''} onChange={event => select(event.target.value)}>{children.map(value => <option value={value.id} key={value.id}>{value.name}</option>)}</select></label>
      <label><span>Thiết bị đang xem</span><select aria-label="Thiết bị đang xem" disabled={connection.busy || !devices.length} value={selectedDevice?.id || ''} onChange={event => child && select(child.id, event.target.value)}>{devices.length ? devices.map(value => <option value={value.id} key={value.id}>{value.name}</option>) : <option value="">Chưa ghép thiết bị</option>}</select></label>
    </div>}
    {selectedDevice && <div className="live-connection-details">
      <span>{selectedDevice.online ? 'Agent trực tuyến' : 'Chưa nhận heartbeat gần đây'}</span>
      <span>Đã áp dụng phiên bản {selectedDevice.policy_version} · máy chủ {connection.loaded?.policy?.version ?? 0}</span>
      {selectedDevice.last_seen && <time dateTime={selectedDevice.last_seen}>Kết nối gần nhất {new Date(selectedDevice.last_seen).toLocaleString('vi-VN')}</time>}
      {family?.display_names_editable && !rename && <Button tone="quiet" size="sm" disabled={connection.busy} onClick={openRename}>Đổi tên hiển thị</Button>}
      <Button tone="danger" size="sm" disabled={connection.busy} onClick={() => setRevoking(selectedDevice)}>Gỡ thiết bị</Button>
    </div>}
    {rename && <form className="family-create-form" onSubmit={saveNames}>
      <h3>Tên hiển thị</h3>
      <LiquidTextField label="Tên phụ huynh" required minLength={2} maxLength={60} value={rename.names.parent_name} onChange={event => editName('parent_name', event.currentTarget.value)} />
      <LiquidTextField label="Tên trẻ" required minLength={2} maxLength={30} value={rename.names.child_name} onChange={event => editName('child_name', event.currentTarget.value)} />
      <LiquidTextField label="Tên thiết bị" required minLength={2} maxLength={60} value={rename.names.device_name} onChange={event => editName('device_name', event.currentTarget.value)} />
      <div className="dialog-actions">
        <Button tone="quiet" disabled={connection.busy} onClick={() => setRename(null)}>Hủy</Button>
        <Button type="submit" disabled={connection.busy}>Lưu tên hiển thị</Button>
      </div>
    </form>}
    {family?.children.filter(value => value.deleted_at).map(value => {
      const pending = purgeState(family.devices.filter(device => device.child_id === value.id));
      return <p role="status" className="live-deletion-state" key={value.id}>{pending ? 'Dữ liệu trên máy chủ đã xóa. Đang chờ Agent xác nhận xóa bộ đệm.' : 'Máy chủ và các Agent đã xác nhận xóa dữ liệu.'}</p>;
    })}
    {child && <AgentDownload />}
    <form className="family-create-form" onSubmit={create}>
      <h3>Thêm hồ sơ trẻ</h3>
      <div className="family-context-fields"><LiquidTextField label="Tên của trẻ" minLength={2} maxLength={30} required value={name} onChange={event => { setName(event.target.value); setCreationId(crypto.randomUUID()); }} /><LiquidTextField label="Tuổi của trẻ" type="number" min={3} max={18} step={1} required value={age} onChange={event => { setAge(event.target.value); setCreationId(crypto.randomUUID()); }} /></div>
      <Button type="submit" tone="quiet" disabled={connection.busy}>Tạo hồ sơ</Button>
    </form>
    {child && <form className="family-create-form" onSubmit={enroll}>
      <h3>Ghép thiết bị Windows</h3>
      <LiquidTextField label="Tên thiết bị mới" required minLength={2} maxLength={40} value={deviceName} onChange={event => setDeviceName(event.target.value)} />
      <p className="live-muted">Nhập mã trên Agent của thiết bị cần ghép. Mỗi mã gồm 8 ký tự và có hạn 10 phút.</p>
      <Button type="submit" tone="quiet" disabled={connection.busy}>Tạo mã ghép</Button>
      {enrollment && <div className="enrollment-result" role="status"><strong>{enrollment.code}</strong><span>{expired ? 'Mã đã hết hạn. Tạo mã mới để ghép.' : `Hết hạn lúc ${new Date(enrollment.expires_at).toLocaleTimeString('vi-VN')}`}</span></div>}
    </form>}
    {(error || connection.error) && <p className="account-error" role="alert">{error || connection.error}</p>}
    <div className="dialog-actions family-manager-actions">
      <Button tone="quiet" disabled={connection.busy} onClick={() => connection.refresh().catch(reason => setError(reason.message))}>Cập nhật trạng thái</Button>
      <Button tone="quiet" disabled={connection.busy} onClick={signOut}>Đăng xuất</Button>
      {onClose && <Button onClick={onClose}>Đóng</Button>}
    </div>
    <ConfirmDialog open={!!revoking} onOpenChange={open => { if (!open) setRevoking(null); }} title="Gỡ thiết bị khỏi gia đình?" description={`Thu hồi phiên Agent của ${revoking?.name || 'thiết bị'}. Thiết bị cần được ghép lại để nhận chính sách và gửi hoạt động.`} confirmLabel="Gỡ thiết bị" danger onConfirm={async () => {
      if (revoking) await connection.revokeDevice(revoking.id);
    }} />
  </div>;
}

export function FamilyManagerDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return <LiquidDialog className="requirements-dialog family-manager-dialog" open={open} onOpenChange={next => { if (!next) onClose(); }} title="Gia đình và thiết bị" description="Chọn hồ sơ, ghép thiết bị và theo dõi việc đồng bộ." closeLabel="Đóng quản lý gia đình"><FamilyManager onClose={onClose} /></LiquidDialog>;
}

export function ParentGate({ children }: { children: React.ReactNode }) {
  const connection = useFamilyConnection();
  if (connection.mode === 'demo') return children;
  if (connection.status === 'signed-out') return <Navigate to="/login" replace />;
  if (connection.status === 'idle' || connection.status === 'loading') {
    return <main className="account-screen"><Panel className="account-panel"><h1>Đang tải gia đình</h1><p role="status">Đang xác minh phiên và tải dữ liệu từ máy chủ…</p></Panel></main>;
  }
  if (connection.status === 'error') {
    return <main className="account-screen"><Panel className="account-panel"><h1>Chưa tải được dữ liệu</h1><p role="alert">{connection.error}</p><div className="dialog-actions"><Button onClick={() => window.location.reload()}>Thử lại</Button><Button tone="quiet" onClick={() => { void connection.enterDemo().catch(() => { /* mutate reports this error through connection.error */ }); }}>Xem bản demo</Button></div></Panel></main>;
  }
  if (!connection.loaded?.view) {
    return <main className="account-screen"><Panel className="account-panel family-setup-panel"><h1>Gia đình của bạn</h1><p className="account-intro">Tạo hồ sơ trẻ rồi ghép Agent để bắt đầu nhận dữ liệu thật.</p><FamilyManager /></Panel></main>;
  }
  return children;
}
