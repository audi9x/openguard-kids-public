import { activityIdentity, dnsDomainCount, rankDnsDomains, reportApplications } from '../lib/activity';
import { useMemo, useState } from 'react';
import { LiquidDialog, LiquidSegmented } from '@liquefy-ui/react';
import { AppWindow, BookOpenCheck, Clock3, Globe2, History } from 'lucide-react';
import { AppMark, Button, EmptyState, Pager } from '../components/ui';
import { fullDate, minutes, shortTime, usageDuration } from '../lib/format';
import { isExemptHostname } from '../state/store';
import { useChildData as useDemo } from '../child/ChildData';
import { allowedPeriods, categoryNames as categories, describeHistory, weekDays as days, type HistoryEntry } from '../child/policyHistory';

const historyGroups = {
  time: { title: 'Thời gian sử dụng', Icon: Clock3 }, web: { title: 'Quy tắc website', Icon: Globe2 },
  app: { title: 'Quy tắc ứng dụng', Icon: AppWindow }, policy: { title: 'Nhật ký gia đình', Icon: History },
};

function HistoryItem({ entry }: { entry: HistoryEntry }) {
  const { group, actor, lines } = describeHistory(entry);
  const { title, Icon } = historyGroups[group];
  return <li>
    <h4><Icon size={15} aria-hidden="true" />{title}</h4>
    {lines.map((line, index) => <p key={index}>{line}</p>)}
    <small>{actor && <span>{actor} · </span>}{Number.isFinite(Date.parse(entry.at))
      ? <time dateTime={entry.at}>{shortTime(entry.at)} · {fullDate(entry.at)}</time>
      : 'Chưa rõ thời điểm'}</small>
  </li>;
}

export default function ChildTransparencyDialog({ onClose }: { onClose: () => void }) {
  const { state, agent, report, reportUnavailable } = useDemo();
  const parentLabel = state.parent.name.startsWith('Phụ huynh ') ? state.parent.name : 'Phụ huynh ' + state.parent.name;
  const [section, setSection] = useState('today');
  const [page, setPage] = useState(1);
  const pageSize = 3;
  const currentPage = Math.min(page, Math.max(1, Math.ceil(state.audit.length / pageSize)));
  const ordered = useMemo(() => [...state.audit].sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0)), [state.audit]);
  const audit = ordered.slice((currentPage - 1) * pageSize, currentPage * pageSize);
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
            {reportUnavailable && <p role="alert">Chưa cập nhật được báo cáo. Con có thể thử lại sau.</p>}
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
            <p>{parentLabel} đặt quy tắc cho con. Đây là phiên bản {state.policy.revision}.</p>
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
              {deniedApps.map(app => <li key={app.id}><strong>{app.name}</strong><p>{parentLabel} đã chọn chặn ứng dụng này. Con có thể gửi yêu cầu nếu cần sử dụng.</p></li>)}
            </ul> : <p>Bố mẹ chưa chặn ứng dụng nào trong danh sách.</p>}
          </section>
          <section className="child-transparency-section">
            <h4>Vì sao website bị chặn?</h4>
            <p>{state.webFilter.enabled ? 'Bố mẹ đang bật bộ lọc website.' : 'Bố mẹ đang tạm dừng bộ lọc website.'} {state.policy.web.includeSubdomains ? 'Quy tắc tên miền áp dụng cả tên miền con.' : 'Quy tắc chỉ áp dụng cho tên miền đã chọn.'}</p>
            {blockedDomains.length ? <ul className="child-rule-list">
              {blockedDomains.map(rule => <li key={rule.id}><strong>{rule.hostname}</strong><p>{parentLabel} đã thêm vào danh sách giới hạn.{!state.webFilter.enabled && ' Quy tắc hiện tạm dừng.'}</p></li>)}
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
            {audit.map(entry => <HistoryItem key={entry.id} entry={entry} />)}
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
