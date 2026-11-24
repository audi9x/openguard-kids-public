import { useRef, useState } from 'react';
import { LiquidDialog } from '@liquefy-ui/react';
import { Download, FileUp } from 'lucide-react';
import { Button, Pager, useFeedback } from '../components/ui';
import { useFamily } from '../live/FamilyProvider';
import type { WebsiteImportTarget } from '../state/types';
import { checkWebsiteImportFile, previewWebsiteImport, WEBSITE_IMPORT_TEMPLATE, WEBSITE_RULE_MAX_COUNT, type WebsiteImportPreview } from '../state/websiteImport';
import './website-import.css';

export function downloadWebsiteTemplate() {
  const url = URL.createObjectURL(new Blob(['\ufeff', WEBSITE_IMPORT_TEMPLATE], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'openguard-website-mau.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const rowLabels = { valid: 'Hợp lệ', duplicate: 'Trùng', invalid: 'Không hợp lệ', protected: 'Miễn chặn' };

export default function WebsiteImportDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const { state, actions, mode, busy, connection } = useFamily();
  const feedback = useFeedback();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<WebsiteImportPreview | null>(null);
  const [target, setTarget] = useState<WebsiteImportTarget | null>(null);
  const [page, setPage] = useState(1);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [reading, setReading] = useState(false);
  const active = useRef(false);
  const currentChildId = mode === 'live' ? connection?.loaded?.child?.id : undefined;
  const changed = !!target && (target.revision !== state.policy.revision || target.childId !== currentChildId);
  const exceedsLimit = !!preview && state.webFilter.rules.length + preview.valid > WEBSITE_RULE_MAX_COUNT;
  const disabled = pending || busy || reading;

  function selectFile(next: File | null) {
    setPreview(null);
    setTarget(null);
    setPage(1);
    setError('');
    setFile(next);
    if (next) {
      try { checkWebsiteImportFile(next); }
      catch (cause) { setError(cause instanceof Error ? cause.message : 'Không đọc được file.'); }
    }
  }

  async function examine() {
    if (!file || active.current) return;
    setError('');
    active.current = true;
    setReading(true);
    try {
      const format = checkWebsiteImportFile(file);
      const text = await file.text();
      const result = previewWebsiteImport(text, format, state.webFilter.rules, state.policy.web);
      setPreview(result);
      setTarget({ revision: state.policy.revision, ...(currentChildId ? { childId: currentChildId } : {}) });
      setPage(1);
    } catch (cause) {
      setPreview(null);
      setTarget(null);
      setError(cause instanceof Error ? cause.message : 'Không đọc được file. Hãy lưu lại bằng UTF-8 và thử lại.');
    } finally { active.current = false; setReading(false); }
  }

  async function confirm() {
    if (!preview?.valid || !target || changed || exceedsLimit || active.current) return;
    active.current = true;
    setPending(true);
    setError('');
    try {
      const result = await actions.importWebsites(preview.hostnames, target);
      feedback(`Đã lưu ${result.added} website vào bộ lọc`, mode === 'live'
        ? `Chính sách phiên bản ${result.revision}. ${result.refreshed ? 'Đang chờ Agent đồng bộ.' : 'Cần tải lại trang để xem trạng thái mới.'}`
        : 'Danh sách đã được lưu một lần trong bản demo.');
      onSaved();
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Chưa xác nhận được máy chủ đã lưu danh sách. Hãy tải lại và xem trước lại.');
    } finally { active.current = false; setPending(false); }
  }

  return <LiquidDialog
    className="og-dialog website-import-dialog"
    open
    onOpenChange={open => { if (!open && !disabled) onClose(); }}
    title="Import danh sách website"
    description={`Thêm quy tắc cho ${state.child.name}. Chỉ lưu sau khi bạn xem trước và xác nhận.`}
    closeLabel="Đóng import danh sách"
  >
    <div className="website-import-content" aria-busy={reading || pending}>
      <div className="website-import-guidance">
        <p>File CSV một cột <strong>domain</strong> hoặc TXT, mỗi dòng một tên miền. URL HTTP(S) được chuyển thành tên miền, không lưu đường dẫn.</p>
        <p>Tối đa 256 KB và 1.000 dòng mỗi lần; bộ lọc tối đa 2.000 website. Dùng mã hóa UTF-8.</p>
        <Button tone="quiet" size="sm" icon={<Download size={15} />} onClick={downloadWebsiteTemplate}>Tải file mẫu</Button>
      </div>
      <div className="website-import-file">
        <label htmlFor="website-import-file">Chọn file CSV hoặc TXT</label>
        <input id="website-import-file" type="file" accept=".csv,.txt,text/csv,text/plain" disabled={disabled} onChange={event => selectFile(event.currentTarget.files?.[0] ?? null)} aria-describedby="website-import-privacy" />
        <p id="website-import-privacy">Nội dung file chỉ được đọc trong trình duyệt. Khi xác nhận, chỉ gửi tên miền hợp lệ qua API chính sách hiện có.</p>
        <Button tone="soft" icon={<FileUp size={16} />} onClick={examine} disabled={!file || disabled}>{reading ? 'Đang đọc file…' : 'Xem trước'}</Button>
      </div>
      {preview && <section className="website-import-preview" aria-label="Xem trước danh sách website">
        <dl className="website-import-counts" aria-label="Kết quả kiểm tra file">
          <div><dt>Hợp lệ</dt><dd>{preview.valid}</dd></div>
          <div><dt>Trùng</dt><dd>{preview.duplicate}</dd></div>
          <div><dt>Không hợp lệ</dt><dd>{preview.invalid}</dd></div>
          <div><dt>Miễn chặn</dt><dd>{preview.protected}</dd></div>
        </dl>
        <p className="website-import-note">Chỉ {preview.valid} tên miền hợp lệ sẽ được thêm. Bỏ qua dòng trùng, lỗi và miễn chặn; giữ nguyên Tổng đài 111, trường học và ngoại lệ đã duyệt.</p>
        <ol className="website-import-rows" aria-label="Chi tiết từng dòng">
          {preview.rows.slice((page - 1) * 8, page * 8).map(row => <li key={row.line} data-status={row.status}>
            <span className="website-import-line">Dòng {row.line}</span>
            <div><strong>{row.hostname ?? 'Dữ liệu không hợp lệ'}</strong><p>{row.message}</p></div>
            <span className="website-import-status">{rowLabels[row.status]}</span>
          </li>)}
        </ol>
        <Pager page={page} total={preview.rows.length} pageSize={8} onChange={setPage} />
        {changed && <p role="alert" className="settings-form-error">Hồ sơ hoặc quy tắc đã thay đổi. Chọn Xem trước để kiểm tra lại trước khi xác nhận.</p>}
        {exceedsLimit && <p role="alert" className="settings-form-error">Danh sách vượt giới hạn 2.000 website của bộ lọc. Hãy giảm số dòng hoặc xóa quy tắc cũ; chưa lưu thay đổi.</p>}
      </section>}
      {error && <p role="alert" className="settings-form-error">{error}</p>}
      <p className="website-import-note">{mode === 'demo' ? 'Chế độ demo: không thay đổi DNS hoặc thiết bị thật.' : 'Toàn bộ tên miền hợp lệ được lưu trong một phiên bản chính sách. Nếu có lỗi hoặc xung đột, kiểm tra lại trước khi thử lại. Agent áp dụng sau khi đồng bộ.'}</p>
      <div className="dialog-actions">
        <Button tone="quiet" disabled={disabled} onClick={onClose}>Hủy</Button>
        <Button disabled={!preview?.valid || !target || disabled || changed || exceedsLimit} onClick={confirm}>{pending ? 'Đang lưu…' : 'Xác nhận thêm vào bộ lọc'}</Button>
      </div>
    </div>
  </LiquidDialog>;
}
