import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';

interface Release { version: string; status: string; url?: string; sha256?: string; code_signing?: string; validation_note?: string }

export default function AgentDownload() {
  const [release, setRelease] = useState<Release | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/agent-release.json', { cache: 'no-store', signal: controller.signal })
      .then(async response => { if (!response.ok) throw new Error('Release metadata unavailable'); return response.json() as Promise<Release>; })
      .then(setRelease).catch(() => { /* A missing release never becomes a fabricated download. */ });
    return () => controller.abort();
  }, []);
  const ready = ['tested', 'lab-tested'].includes(release?.status || '') && /^https:\/\//.test(release?.url || '') && /^[a-f0-9]{64}$/i.test(release?.sha256 || '');
  return <section className="family-create-form agent-installation-guide" aria-label="Cài đặt OpenGuard Kids trên Windows">
    <h3>1. Tải ứng dụng Windows</h3>
    {ready && release ? <>
      <a className="settings-inline-link" href={release.url} download="OpenGuardKids-Setup.exe"><Download size={16} />Tải OpenGuard Kids cho Windows</a>
      <p className="live-muted">Phiên bản {release.version} · Windows 10/11 x64 · {release.code_signing === 'unsigned' ? 'Chưa ký mã; Windows có thể hiện cảnh báo nhà phát hành.' : 'Xem thông tin chữ ký trong bộ cài.'}</p>
      {release.validation_note && <p className="live-muted">{release.validation_note}</p>}
      <details className="live-muted"><summary>Kiểm tra SHA-256</summary><code>{release.sha256}</code></details>
    </> : <p className="live-muted">Bộ cài đang được kiểm thử trên Windows. Liên kết tải sẽ xuất hiện sau khi bản phát hành được xác minh.</p>}
    <h3>2. Cài đặt trên máy của con</h3>
    <p className="live-muted">Chạy bộ cài bằng quyền Administrator, hoàn tất cài đặt rồi mở OpenGuard Kids trong tài khoản Windows chuẩn của con. Ứng dụng luôn hiển thị biểu tượng ở khay hệ thống.</p>
    <h3>3. Ghép với gia đình</h3>
    <p className="live-muted">Chọn hồ sơ trẻ và tạo mã ghép bên dưới. Nhập mã vào ứng dụng trên máy của con trong 10 phút. Khi kết nối, tên thiết bị, heartbeat và phiên bản quy tắc sẽ xuất hiện tại đây.</p>
  </section>;
}
