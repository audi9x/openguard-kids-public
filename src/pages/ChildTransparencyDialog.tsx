import { activityIdentity, dnsDomainCount, rankDnsDomains, reportApplications } from '../lib/activity';
import { useState } from 'react';
import { LiquidDialog, LiquidSegmented } from '@liquefy-ui/react';
import { AppWindow, BookOpenCheck, Globe2, History } from 'lucide-react';
import { AppMark, Button, EmptyState, Pager } from '../components/ui';
import { fullDate, minutes, shortTime, usageDuration } from '../lib/format';
import { isExemptHostname } from '../state/store';
import { useChildData as useDemo } from '../child/ChildData';
import type { WebCategory } from '../state/types';

const categories: Record<WebCategory, string> = {
  education: 'Giáo dục',
  entertainment: 'Giải trí',
  social: 'Mạng xã hội',
  games: 'Trò chơi',
  'age-restricted': 'Không phù hợp lứa tuổi',
  unclassified: 'Chưa phân loại',
};
const days = ['Thứ Hai', 'Thứ Ba', 'Thứ Tư', 'Thứ Năm', 'Thứ Sáu', 'Thứ Bảy', 'Chủ nhật'];

function slotTime(slot: number) {
  return `${Math.floor(slot / 2).toString().padStart(2, '0')}:${slot % 2 ? '30' : '00'}`;
}

function allowedPeriods(slots: boolean[]) {
  const periods: string[] = [];
  let start = -1;
  for (let slot = 0; slot <= slots.length; slot += 1) {
    if (slots[slot] && start === -1) start = slot;
    if (!slots[slot] && start !== -1) {
      periods.push(`${slotTime(start)}–${slotTime(slot)}`);
      start = -1;
    }
  }
  return periods.length ? periods.join(', ') : 'Chưa có giờ được phép';
}

export default function ChildTransparencyDialog({ onClose }: { onClose: () => void }) {
  const { state, agent, report } = useDemo();
  const [section, setSection] = useState('today');
  const [page, setPage] = useState(1);
  const pageSize = 3;
  const currentPage = Math.min(page, Math.max(1, Math.ceil(state.audit.length / pageSize)));
  const audit = state.audit.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const apps = agent ? report ? reportApplications(report, state).slice(0, 10) : []
    : [...state.apps].filter(app => app.usedMinutes > 0).sort((first, second) => second.usedMinutes - first.usedMinutes).slice(0, 10)
      .map(app => ({ ...app, icon: app.processName || app.id }));
  const domains = rankDnsDomains(agent ? report?.domains ?? [] : state.domainUsage);
  const deniedApps = state.apps.filter(app => !app.allowed);
  const blockedDomains = state.webFilter.rules.filter(rule => rule.enabled
    && !isExemptHostname(rule.hostname, state.policy.web)
    && !state.policy.web.approvedDomains.includes(rule.hostname));

  return (
    <LiquidDialog
      className="child-transparency-dialog"
      title="Hoạt động & quy tắc"
      description="Con xem cùng dữ liệu với bố mẹ."
      closeLabel="Đóng hoạt động và quy tắc"
      open
      onOpenChange={open => { if (!open) onClose(); }}
    >
      <LiquidSegmented
        label="Nội dung dành cho con"
        size="sm"
        value={section}
        onValueChange={value => { setSection(value); setPage(1); }}
        options={[
          { value: 'today', label: 'Hôm nay' },
          { value: 'rules', label: 'Quy tắc' },
          { value: 'history', label: 'Lịch sử' },
        ]}
      />
      <div className="child-transparency-content" role="region" aria-label="Chi tiết hoạt động và quy tắc" tabIndex={0} key={section}>
        {section === 'today' && <>
          <section className="child-transparency-section">
            <h3>Hôm nay em đã dùng gì</h3>
            <p>Con đã dùng máy tính {minutes(state.device.usedMinutes)}.</p>
            <h4><AppWindow size={15} />Ứng dụng dùng nhiều nhất</h4>
            {apps.length ? <ul className="child-usage-list" aria-label="Thời gian theo ứng dụng của con">
              {apps.map(app => <li key={app.id}><AppMark id={app.icon} /><strong>{app.name}</strong><span>{agent ? usageDuration(app.usedMinutes * 60) : minutes(app.usedMinutes)}</span></li>)}
            </ul> : <p>Hôm nay chưa có hoạt động ứng dụng.</p>}
          </section>
          <section className="child-transparency-section">
            <h4><Globe2 size={15} />Truy vấn tên miền</h4>
            {domains.length ? <ul className="child-domain-list" aria-label="Số lượt truy vấn DNS">
              {domains.map(domain => <li key={domain.hostname}><strong>{activityIdentity(domain.hostname).name}</strong><span>{dnsDomainCount(domain)}</span></li>)}
            </ul> : <p>Hôm nay chưa có lượt truy vấn DNS.</p>}
            <p className="child-transparency-note">Báo cáo hiển thị thời gian dùng ứng dụng và số lượt DNS theo tên miền.</p>
          </section>
        </>}
        {section === 'rules' && <>
          <section className="child-transparency-section">
            <h3><BookOpenCheck size={17} />Quy tắc do bố mẹ đặt</h3>
            <p>Phụ huynh {state.parent.name} đặt quy tắc cho con. Đây là phiên bản {state.policy.revision}.</p>
            <dl className="child-rule-facts">
              <div><dt>Ngày thường</dt><dd>{minutes(state.policy.time.weekdayMinutes)}</dd></div>
              <div><dt>Cuối tuần</dt><dd>{minutes(state.policy.time.weekendMinutes)}</dd></div>
              <div><dt>Hôm nay</dt><dd>{minutes(state.device.dailyLimitMinutes)}</dd></div>
            </dl>
            <p>Ngoài giờ được phép hoặc khi hết hạn mức, máy sẽ cần nghỉ. Quy tắc có nhắc trước 10, 5 và 1 phút, rồi dành 60 giây ân hạn để con lưu bài.</p>
            <h4>Giờ được phép trong tuần</h4>
            <ul className="child-week-summary">
              {state.policy.time.weeklySlots.map((slots, index) => <li key={days[index]}><strong>{days[index]}</strong><span>{allowedPeriods(slots)}</span></li>)}
            </ul>
          </section>
          <section className="child-transparency-section">
            <h4>Vì sao ứng dụng bị chặn?</h4>
            {deniedApps.length ? <ul className="child-rule-list">
              {deniedApps.map(app => <li key={app.id}><strong>{app.name}</strong><p>Phụ huynh {state.parent.name} đã chọn chặn ứng dụng này. Con có thể gửi yêu cầu nếu cần sử dụng.</p></li>)}
            </ul> : <p>Bố mẹ chưa chặn ứng dụng nào trong danh sách.</p>}
          </section>
          <section className="child-transparency-section">
            <h4>Vì sao website bị chặn?</h4>
            <p>{state.webFilter.enabled ? 'Bố mẹ đang bật bộ lọc website.' : 'Bố mẹ đang tạm dừng bộ lọc website.'} {state.policy.web.includeSubdomains ? 'Quy tắc tên miền áp dụng cả tên miền con.' : 'Quy tắc chỉ áp dụng cho tên miền đã chọn.'}</p>
            {blockedDomains.length ? <ul className="child-rule-list">
              {blockedDomains.map(rule => <li key={rule.id}><strong>{rule.hostname}</strong><p>Phụ huynh {state.parent.name} đã thêm vào danh sách giới hạn.{!state.webFilter.enabled && ' Quy tắc hiện tạm dừng.'}</p></li>)}
            </ul> : <p>Danh sách tên miền đang chặn còn trống.</p>}
            {state.policy.web.approvedDomains.length > 0 && <p>Những địa chỉ bố mẹ đã đồng ý riêng gồm {state.policy.web.approvedDomains.join(', ')}. Ngoại lệ được ưu tiên hơn quy tắc chặn tên miền và nhóm website.{state.policy.web.includeSubdomains ? ' Nếu bố mẹ duyệt tên miền gốc, địa chỉ www tương ứng cũng được phép.' : ' Ngoại lệ áp dụng cho đúng địa chỉ được duyệt.'}</p>}
            <p>Nhóm đang giới hạn theo cấu hình của bố mẹ{state.policy.web.blockedCategories.length ? ` gồm ${state.policy.web.blockedCategories.map(category => categories[category]).join(', ')}.` : ' hiện chưa có.'}</p>
            <p>SafeSearch {state.policy.web.safeSearch ? 'được bật trong cấu hình' : 'đang tắt trong cấu hình'} để tìm kiếm phù hợp lứa tuổi.</p>
            <h4>Những nơi được ưu tiên an toàn</h4>
            <p>Tổng đài bảo vệ trẻ em 111 (tongdai111.vn) luôn nằm trong danh sách miễn chặn. Quy tắc an toàn dành riêng quyền tiếp cận dịch vụ khẩn cấp của Windows.</p>
            {state.policy.web.schoolDomains.length ? <p>Cổng trường học miễn chặn gồm {state.policy.web.schoolDomains.join(', ')}.</p> : <p>Bố mẹ chưa thêm tên miền trường học. Con có thể nhờ bố mẹ bổ sung.</p>}
          </section>
        </>}
        {section === 'history' && <section className="child-transparency-section child-policy-history">
          <h3><History size={17} />Lịch sử đổi quy tắc</h3>
          {audit.length ? <ol className="child-audit-list">
            {audit.map(entry => <li key={entry.id}>
              <strong>{entry.summary}</strong>
              <p>{entry.actor} · <time dateTime={entry.at}>{shortTime(entry.at)} · {fullDate(entry.at)}</time> · phiên bản {entry.revision}</p>
              <dl><div><dt>Trước</dt><dd>{entry.before || 'Chưa có'}</dd></div><div><dt>Sau</dt><dd>{entry.after || 'Chưa có'}</dd></div></dl>
            </li>)}
          </ol> : <EmptyState icon={<History />} title="Chưa có thay đổi quy tắc" description="Khi bố mẹ đổi quy tắc, con sẽ xem được ai thay đổi và nội dung trước, sau tại đây." />}
          <Pager page={currentPage} total={state.audit.length} pageSize={pageSize} onChange={setPage} />
        </section>}
      </div>
      <footer className="child-transparency-footer">
        <p>{agent ? 'Dữ liệu từ Agent trên máy này. Ngoại tuyến hiển thị bản đồng bộ gần nhất.' : 'Bản demo trong trình duyệt. Quy tắc hiện chưa tác động đến Windows.'}</p>
        <Button size="sm" onClick={onClose}>Đóng</Button>
      </footer>
    </LiquidDialog>
  );
}
