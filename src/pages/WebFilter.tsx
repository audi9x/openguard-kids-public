import { activityIdentity, dnsDomainCount } from '../lib/activity';
import { AppMark } from '../components/ui';
import { useState, type CSSProperties, type FormEvent } from 'react';
import { LiquidDialog, LiquidSegmented, LiquidSwitch, LiquidTextField } from '@liquefy-ui/react';
import { Download, FileUp, Globe2, LockKeyhole, Plus, Settings2, ShieldCheck, Trash2 } from 'lucide-react';
import { Button, ConfirmDialog, EmptyState, PageHeader, Pager, Panel, useCompact, useFeedback } from '../components/ui';
import { normalizeHostname as normalizeDomain } from '../state/store';
import { useFamily as useDemo } from '../live/FamilyProvider';
import type { WebCategory, WebPolicy, WebsiteRule } from '../state/types';
import WebsiteImportDialog, { downloadWebsiteTemplate } from './WebsiteImportDialog';
import './settings-pages.css';
import './web-policy.css';

const categories: { value: WebCategory; label: string; description: string }[] = [
  { value: 'education', label: 'Giáo dục', description: 'Trường học, thư viện và học trực tuyến.' },
  { value: 'entertainment', label: 'Giải trí', description: 'Nội dung thư giãn phù hợp với con.' },
  { value: 'social', label: 'Mạng xã hội', description: 'Các nền tảng giao tiếp cộng đồng.' },
  { value: 'games', label: 'Trò chơi', description: 'Các website trò chơi trực tuyến.' },
  { value: 'age-restricted', label: 'Không phù hợp lứa tuổi', description: 'Nội dung được phân loại ngoài độ tuổi của con.' },
  { value: 'unclassified', label: 'Chặn website chưa phân loại', description: 'Khi bật, những website chưa được hệ thống phân loại sẽ bị hạn chế truy cập, trừ các website được phụ huynh cho phép hoặc thuộc danh sách miễn chặn.' },
];

function normalizeHostname(value: string): string | null {
  try {
    const url = new URL(value.includes('://') ? value.trim() : `https://${value.trim()}`);
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || url.port || (url.pathname !== '/' && url.pathname !== '') || url.search || url.hash) return null;
    return normalizeDomain(value);
  } catch { return null; }
}

function WebPolicyDialog({ onClose }: { onClose: () => void }) {
  const { state, actions, mode, busy } = useDemo();
  const feedback = useFeedback();
  const [section, setSection] = useState('categories');
  const [initialApprovedDomains] = useState(() => [...state.policy.web.approvedDomains]);
  const [draft, setDraft] = useState<WebPolicy>(() => ({
    ...state.policy.web,
    blockedCategories: [...state.policy.web.blockedCategories],
    schoolDomains: [...state.policy.web.schoolDomains],
    approvedDomains: [...state.policy.web.approvedDomains],
  }));
  const [schoolDomain, setSchoolDomain] = useState('');
  const [error, setError] = useState('');

  function addSchool() {
    const hostname = normalizeHostname(schoolDomain);
    if (!hostname) { setError('Nhập tên miền trường học hợp lệ, không kèm đường dẫn.'); return; }
    if (hostname === 'tongdai111.vn' || draft.schoolDomains.includes(hostname)) {
      setError('Tên miền này đã được miễn chặn.');
      return;
    }
    setDraft(current => ({ ...current, schoolDomains: [...current.schoolDomains, hostname] }));
    setSchoolDomain('');
    setError('');
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (schoolDomain.trim()) {
      setError('Chọn Thêm tên miền để xác nhận mục còn đang nhập trước khi lưu.');
      setSection('exemptions');
      return;
    }
    try {
      const revokedApprovals = initialApprovedDomains.filter(hostname => !draft.approvedDomains.includes(hostname));
      await actions.setWebPolicy(draft, revokedApprovals);
      feedback('Đã lưu cấu hình bộ lọc', mode === 'live' ? 'Đang chờ Agent áp dụng chính sách.' : 'Cấu hình được lưu trong bản demo của gia đình.');
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Chưa lưu được cấu hình. Vui lòng thử lại.');
    }
  }

  return (
    <LiquidDialog
      className="og-dialog web-policy-dialog"
      open
      onOpenChange={open => { if (!open) onClose(); }}
      title="Cấu hình bộ lọc"
      description="Thiết lập nhóm website, tìm kiếm và các địa chỉ luôn được bảo vệ."
      closeLabel="Đóng cấu hình bộ lọc"
    >
      <form className="web-policy-form" onSubmit={save} noValidate>
        <LiquidSegmented
          label="Nhóm cấu hình bộ lọc"
          value={section}
          onValueChange={setSection}
          size="sm"
          options={[
            { value: 'categories', label: 'Phân loại' },
            { value: 'options', label: 'Tùy chọn' },
            { value: 'exemptions', label: 'Miễn chặn' },
          ]}
        />
        {section === 'categories' && (
          <section className="web-policy-content" aria-label="Sáu nhóm phân loại website">
            <p className="web-policy-intro">Bật công tắc để chặn nhóm tương ứng. Cấu hình mặc định dành cho trẻ 6–11 tuổi.</p>
            <div className="web-category-list">
              {categories.map(category => (
                <div className="web-policy-toggle" key={category.value}>
                  <div>
                    <strong>{category.label}</strong>
                    <p>{category.description}</p>
                  </div>
                  <LiquidSwitch
                    label={category.value === 'unclassified' ? category.label : `Chặn nhóm ${category.label}`}
                    checked={draft.blockedCategories.includes(category.value)}
                    onCheckedChange={blocked => setDraft(current => ({
                      ...current,
                      blockedCategories: blocked
                        ? [...current.blockedCategories, category.value]
                        : current.blockedCategories.filter(value => value !== category.value),
                    }))}
                  />
                </div>
              ))}
            </div>
          </section>
        )}
        {section === 'options' && (
          <section className="web-policy-content" aria-label="Tùy chọn DNS">
            <div className="web-policy-toggle">
              <div><strong>SafeSearch</strong><p>Yêu cầu tìm kiếm an toàn qua chính sách DNS của Agent.</p></div>
              <LiquidSwitch label="Bật SafeSearch" checked={draft.safeSearch} onCheckedChange={safeSearch => setDraft(current => ({ ...current, safeSearch }))} />
            </div>
            <div className="web-policy-toggle">
              <div><strong>Bao gồm tên miền con</strong><p>Quy tắc example.com áp dụng cả cho play.example.com.</p></div>
              <LiquidSwitch label="Chặn cả tên miền con" checked={draft.includeSubdomains} onCheckedChange={includeSubdomains => setDraft(current => ({ ...current, includeSubdomains }))} />
            </div>
            <p className="web-policy-info">Các địa chỉ miễn chặn được ưu tiên hơn mọi nhóm và quy tắc chặn.</p>
          </section>
        )}
        {section === 'exemptions' && (
          <section className="web-policy-content" aria-label="Danh sách miễn chặn">
            <p className="web-policy-intro">Tổng đài 111 và các tên miền trường học đã lưu luôn được miễn chặn, kể cả tên miền con.</p>
            <ul className="web-exemption-list">
              <li>
                <LockKeyhole size={15} />
                <span><strong>tongdai111.vn</strong><small>Tổng đài quốc gia bảo vệ trẻ em 111</small></span>
                <span className="web-exemption-fixed">Cố định</span>
              </li>
              {draft.schoolDomains.map(hostname => (
                <li key={hostname}>
                  <LockKeyhole size={15} />
                  <span><strong>{hostname}</strong><small>Cổng thông tin trường học</small></span>
                  {state.policy.web.schoolDomains.includes(hostname)
                    ? <span className="web-exemption-fixed">Đã lưu</span>
                    : (
                      <Button
                        tone="quiet"
                        size="sm"
                        aria-label={`Bỏ tên miền chưa lưu ${hostname}`}
                        onClick={() => setDraft(current => ({ ...current, schoolDomains: current.schoolDomains.filter(value => value !== hostname) }))}
                      >Bỏ</Button>
                    )}
                </li>
              ))}
            </ul>
            <div className="web-school-field">
              <LiquidTextField
                label="Tên miền trường học"
                value={schoolDomain}
                placeholder="school.edu.vn"
                onChange={event => { setSchoolDomain(event.currentTarget.value); setError(''); }}
                onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); addSchool(); } }}
                aria-invalid={!!error}
              />
              <Button tone="soft" size="sm" icon={<Plus size={15} />} onClick={addSchool}>Thêm tên miền</Button>
            </div>
            <div className="web-approved-heading">
              <h3>Website đã được duyệt</h3>
              <p>Mỗi mục áp dụng cho đúng tên miền đã duyệt, được ưu tiên hơn nhóm và quy tắc chặn cấp cha. Chọn Lưu bộ lọc để xác nhận thay đổi.</p>
            </div>
            {draft.approvedDomains.length ? (
              <ul className="web-exemption-list" aria-label="Website đã được duyệt">
                {draft.approvedDomains.map(hostname => (
                  <li key={hostname}>
                    <Globe2 size={15} />
                    <span><strong>{hostname}</strong><small>Ngoại lệ từ yêu cầu đã được đồng ý</small></span>
                    <Button
                      tone="quiet"
                      size="sm"
                      aria-label={`Thu hồi quyền truy cập ${hostname}`}
                      onClick={() => setDraft(current => ({
                        ...current,
                        approvedDomains: current.approvedDomains.filter(value => value !== hostname),
                      }))}
                    >Thu hồi</Button>
                  </li>
                ))}
              </ul>
            ) : <p className="web-policy-info">Chưa có website được duyệt từ yêu cầu của con.</p>}
            <p className="web-policy-info">Quyền gọi khẩn cấp của Windows phải luôn khả dụng khi máy bị khóa. Phần này cần được kiểm chứng với Windows Agent.</p>
          </section>
        )}
        {error && <p className="settings-form-error" role="alert">{error}</p>}
        <p className="web-policy-demo">{mode === 'demo' ? 'Đây là cấu hình demo. DNS và SafeSearch trên Windows chưa được áp dụng.' : 'DNS và SafeSearch chỉ đổi sau khi Agent đồng bộ chính sách.'}</p>
        <div className="dialog-actions">
          <Button tone="quiet" onClick={onClose}>Hủy</Button>
          <Button type="submit" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu bộ lọc'}</Button>
        </div>
      </form>
    </LiquidDialog>
  );
}

export default function WebFilter() {
  const { state, actions, mode, busy } = useDemo();
  const compact = useCompact();
  const feedback = useFeedback();
  const [page, setPage] = useState(1);
  const [addOpen, setAddOpen] = useState(false);
  const [hostname, setHostname] = useState('');
  const [error, setError] = useState('');
  const [deleting, setDeleting] = useState<WebsiteRule | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [policyOpen, setPolicyOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [reasonRuleId, setReasonRuleId] = useState<string | null>(null);
  // Two complete rows leave room for wrapped hostnames and the live sync note
  // above the fixed mobile dock; longer lists remain available through Pager.
  const pageSize = compact ? 2 : 5;
  const currentPage = Math.min(page, Math.max(1, Math.ceil(state.webFilter.rules.length / pageSize)));
  const rules = state.webFilter.rules.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const reasonRule = state.webFilter.rules.find(rule => rule.id === reasonRuleId);
  const approvedWithinRule = reasonRule
    ? state.policy.web.approvedDomains.filter(hostname => hostname === reasonRule.hostname
      || (state.policy.web.includeSubdomains && hostname.endsWith(`.${reasonRule.hostname}`))).length
    : 0;

  function startAdd() { setHostname(''); setError(''); setAddOpen(true); }
  async function add(event: FormEvent) {
    event.preventDefault();
    const normalized = normalizeHostname(hostname);
    if (!normalized) { setError('Nhập tên miền hợp lệ, ví dụ example.com; không kèm đường dẫn.'); return; }
    if (state.webFilter.rules.some(rule => rule.hostname.replace(/^www\./, '').toLowerCase() === normalized)) { setError('Website này đã có trong danh sách.'); return; }
    try {
      await actions.addWebsite(normalized);
      setPage(1);
      setAddOpen(false);
      feedback('Đã thêm website vào bộ lọc', normalized);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa thể thêm website. Vui lòng thử lại.'); }
  }

  return <div className="page settings-page web-filter-page">
    <PageHeader title="Lọc web" eyebrow="Không gian số an toàn" description="Giữ việc khám phá trực tuyến của con trong giới hạn phù hợp." back={compact ? '/parent/device' : undefined} action={<Button icon={<Plus size={17} />} onClick={startAdd}>Thêm website</Button>} />
    {error && !addOpen && <p role="alert" className="settings-form-error">{error}</p>}
    <Panel className="web-protection-panel"><span className="settings-feature-icon"><ShieldCheck /></span><div><div className="web-protection-title"><h2>Bảo vệ web</h2><Button tone="quiet" size="sm" className="web-policy-trigger" aria-label="Cấu hình bộ lọc" icon={<Settings2 size={14} />} onClick={() => setPolicyOpen(true)}>Cấu hình</Button></div><p>{state.webFilter.enabled ? mode === 'live' ? 'Chính sách đã lưu. Trạng thái bảo vệ phụ thuộc Agent và đường DNS.' : 'Các website đã chọn đang được chặn.' : 'Bộ lọc đang tạm dừng. Quy tắc của bạn vẫn được lưu.'}</p></div><LiquidSwitch label="Bật bộ lọc web" checked={state.webFilter.enabled} disabled={busy} onCheckedChange={async enabled => { try { await actions.setWebFilterEnabled(enabled); feedback(mode === 'live' ? 'Đã lưu chính sách bộ lọc' : enabled ? 'Đã bật bộ lọc web' : 'Đã tạm dừng bộ lọc web'); } catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa lưu được bộ lọc.'); } }} /></Panel>
    <Panel className="settings-list-panel websites-panel">
      <div className="settings-panel-heading website-list-heading"><div><h2>Danh sách website</h2><p>{state.webFilter.rules.length} website trong bộ lọc</p></div><div className="website-list-actions"><div className="website-import-toolbar"><Button tone="quiet" size="sm" icon={<Download size={14} />} onClick={downloadWebsiteTemplate}>Tải file mẫu</Button><Button tone="soft" size="sm" icon={<FileUp size={14} />} disabled={busy} onClick={() => setImportOpen(true)}>Import danh sách</Button></div><span className="settings-count"><Globe2 size={16} />{state.webFilter.rules.length}</span></div></div>
      {rules.length ? <div className="website-rules" style={{ '--website-page-size': pageSize } as CSSProperties}>{rules.map(rule => {
        const dnsActivity = state.domainUsage.find(item => item.hostname === rule.hostname);
        const displayName = activityIdentity(rule.hostname).name;
        return <article className="website-rule" key={rule.id}>
          <span className="website-icon"><AppMark id={rule.hostname} /></span>
          <div className="website-rule-copy">
            <h3 aria-label={rule.hostname}><button type="button" className="website-reason-trigger" aria-label={`Vì sao chặn ${rule.hostname}`} onClick={() => setReasonRuleId(rule.id)}>{displayName}</button></h3>
            <p>{!state.webFilter.enabled ? 'Bộ lọc đang tạm dừng' : rule.enabled ? 'Chính sách: chặn' : 'Quy tắc đã tắt'}</p>
            {(displayName !== rule.hostname || dnsActivity) && <p>{[displayName !== rule.hostname && rule.hostname, dnsActivity && dnsDomainCount(dnsActivity)].filter(Boolean).join(' · ')}</p>}
          </div>
          <LiquidSwitch label={`Chặn ${rule.hostname}`} checked={rule.enabled} disabled={busy} onCheckedChange={async enabled => { try { await actions.updateWebsite(rule.id, enabled); feedback(mode === 'live' ? 'Đã lưu quy tắc' : enabled ? 'Đã bật quy tắc chặn' : 'Đã tắt quy tắc chặn', rule.hostname); } catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa lưu được quy tắc.'); } }} />
          <Button tone="quiet" size="sm" className="settings-remove-button" icon={<Trash2 size={16} />} aria-label={`Xóa ${rule.hostname}`} onClick={() => { setDeleting(rule); setDeleteOpen(true); }}><span>Xóa</span></Button>
        </article>;
      })}</div> : <EmptyState icon={<Globe2 />} title="Chưa có website trong bộ lọc" description="Thêm tên miền bạn muốn giới hạn trên thiết bị của con." action={<Button icon={<Plus size={16} />} onClick={startAdd}>Thêm website</Button>} />}
      <Pager page={currentPage} total={state.webFilter.rules.length} pageSize={pageSize} onChange={setPage} />
    </Panel>
    <p className="settings-footnote"><ShieldCheck size={15} />{mode === 'demo' ? 'Chỉ mô phỏng quy tắc trong trình duyệt, không chặn kết nối thật.' : 'Theo dõi phiên bản đã áp dụng tại Thiết bị. Việc lưu chính sách chưa phải xác nhận thực thi.'}</p>
    <LiquidDialog className="og-dialog settings-edit-dialog" open={addOpen} onOpenChange={setAddOpen} title="Thêm website" description="Nhập tên miền bạn muốn giới hạn cho con." closeLabel="Đóng"><form className="settings-dialog-form" onSubmit={add} onInvalid={() => setError('Vui lòng nhập tên miền website.')}><LiquidTextField autoFocus label="Tên miền website" placeholder="example.com" required value={hostname} onChange={event => { setHostname(event.currentTarget.value); setError(''); }} aria-invalid={!!error} hint="Ví dụ: example.com hoặc https://example.com" />{error && <p className="settings-form-error" role="alert">{error}</p>}<div className="dialog-actions"><Button tone="quiet" onClick={() => setAddOpen(false)}>Hủy</Button><Button type="submit" disabled={busy}>{busy ? 'Đang lưu…' : 'Thêm vào bộ lọc'}</Button></div></form></LiquidDialog>
    <ConfirmDialog open={deleteOpen} onOpenChange={setDeleteOpen} title="Xóa website khỏi bộ lọc?" description={`${deleting?.hostname ?? 'Website này'} sẽ không còn nằm trong danh sách quy tắc của bạn.`} confirmLabel="Xóa website" danger onConfirm={async () => { if (deleting) { await actions.removeWebsite(deleting.id); feedback('Đã xóa website khỏi bộ lọc', deleting.hostname); setDeleteOpen(false); } }} />
    {policyOpen && <WebPolicyDialog onClose={() => setPolicyOpen(false)} />}
    {importOpen && <WebsiteImportDialog onClose={() => setImportOpen(false)} onSaved={() => setPage(1)} />}
    <LiquidDialog className="og-dialog website-reason-dialog" open={!!reasonRule} onOpenChange={open => { if (!open) setReasonRuleId(null); }} title="Vì sao website bị giới hạn?" description={reasonRule?.hostname} closeLabel="Đóng lý do giới hạn"><div className="website-reason-content"><p><strong>{state.parent.name}</strong> đã đặt quy tắc giới hạn website này cho {state.child.name}.</p><p>{state.policy.web.includeSubdomains ? 'Phạm vi gồm tên miền này và toàn bộ tên miền con.' : 'Phạm vi chỉ gồm tên miền này.'}</p>{approvedWithinRule > 0 && <p>{approvedWithinRule} tên miền cụ thể trong phạm vi này đã được phụ huynh duyệt ngoại lệ.</p>}<p>{!state.webFilter.enabled ? 'Bộ lọc hiện đang tạm dừng.' : reasonRule?.enabled ? mode === 'live' ? 'Quy tắc chặn đã được lưu. Thiết bị áp dụng sau khi Agent đồng bộ.' : 'Quy tắc chặn đang được bật trong bản demo.' : 'Quy tắc chặn hiện đang tắt.'}</p><div className="dialog-actions"><Button onClick={() => setReasonRuleId(null)}>Đóng</Button></div></div></LiquidDialog>
  </div>;
}
