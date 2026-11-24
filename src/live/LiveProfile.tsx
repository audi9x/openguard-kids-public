import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Button, ConfirmDialog, PageHeader, Panel, useFeedback } from '../components/ui';
import { PrivacyDialog } from '../components/PrivacyDialog';
import { FamilyManagerDialog } from './FamilyManager';
import { useFamily, useFamilyConnection } from './FamilyProvider';

export default function LiveProfile() {
  const { state, actions, busy } = useFamily();
  const connection = useFamilyConnection();
  const navigate = useNavigate();
  const feedback = useFeedback();
  const [familyOpen, setFamilyOpen] = useState(false);
  const [privacyOpen, setPrivacyOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [error, setError] = useState('');
  async function logout() {
    try { await connection.logout(); navigate('/login', { replace: true }); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa đăng xuất được.'); }
  }
  return <div className="page settings-page profile-page">
    <PageHeader title="Hồ sơ gia đình" eyebrow="Kết nối thật" description="Tài khoản, hồ sơ trẻ và các thiết bị đã ghép." action={<Button tone="quiet" onClick={() => setFamilyOpen(true)}>Gia đình và thiết bị</Button>} />
    <Panel className="live-profile-panel">
      <div className="live-profile-info"><strong>{state.parent.name}</strong><span>{state.parent.email}</span></div>
      <div className="live-profile-info"><strong>{state.child.name} · {state.child.age} tuổi</strong><span>{state.device.name}</span></div>
      <p className="live-muted">Dữ liệu hiển thị được tải từ Supabase. Các thông số thời gian và kết quả thực thi đến từ Agent đã ghép.</p>
      <div className="profile-requirements-actions">
        <Button tone="quiet" disabled={busy} onClick={() => setPrivacyOpen(true)}>Quyền riêng tư</Button>
        <Button tone="danger" disabled={busy} onClick={() => setDeleteOpen(true)}>Xóa toàn bộ dữ liệu của con tôi</Button>
        <Button tone="quiet" disabled={busy} onClick={logout}>Đăng xuất</Button>
      </div>
      {error && <p role="alert" className="account-error">{error}</p>}
    </Panel>
    <FamilyManagerDialog open={familyOpen} onClose={() => setFamilyOpen(false)} />
    <PrivacyDialog open={privacyOpen} onClose={() => setPrivacyOpen(false)} live />
    <ConfirmDialog open={deleteOpen} onOpenChange={setDeleteOpen} title="Xóa toàn bộ dữ liệu của con tôi?" description={`Xóa dữ liệu của ${state.child.name} trên máy chủ và gửi yêu cầu xóa bộ đệm đến các Agent. Agent ngoại tuyến sẽ cần kết nối lại để xác nhận. Hồ sơ này sẽ ngừng sử dụng.`} confirmLabel="Xóa dữ liệu của con" danger onConfirm={async () => {
      await actions.clearChildActivity();
      feedback('Đã tiếp nhận yêu cầu xóa', 'Theo dõi xác nhận xóa bộ đệm trong Gia đình và thiết bị.');
    }} />
  </div>;
}
