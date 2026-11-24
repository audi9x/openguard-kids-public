import type { ReactNode } from 'react';
import { Link, NavLink } from 'react-router-dom';
import { Bell, Home, Info, MessageCircle, ShieldCheck } from 'lucide-react';

export default function ChildFrame({ children, agent, connection, active = 'home', unread = 0, pending = false, onStatus }: {
  children: ReactNode; agent: boolean; connection: string; active?: string; unread?: number;
  pending?: boolean; onStatus?: () => void;
}) {
  const tabs = [{ id: 'home', label: 'Trang chính', to: '/child', Icon: Home }, { id: 'requests', label: 'Yêu cầu', to: '/child/requests', Icon: MessageCircle }, { id: 'notifications', label: 'Thông báo', to: '/child/notifications', Icon: Bell }];
  return <main className="child-experience"><div className={`child-companion${active === 'notifications' ? ' child-companion--notifications' : ''}`}>
    <header className="child-companion-header">
      <Link className="child-brand" to={agent ? '/child?agent=1' : '/child'}><span><ShieldCheck size={22} /></span><strong>OpenGuard Kids<small>Người bạn đồng hành</small></strong></Link>
      <span className={`child-connection ${connection === 'Đã đồng bộ chính sách' || !agent ? '' : 'child-connection--offline'}`}><i />{connection}</span>
      {agent && <button className="child-status-trigger" type="button" aria-label="Trạng thái ứng dụng" disabled={!onStatus} onClick={onStatus}><Info size={16} /></button>}
    </header>
    <nav className="child-tabs" aria-label="Điều hướng dành cho con">
      {tabs.map(({ id, label, to, Icon }) => pending
        ? <span className={id === 'home' ? 'active' : ''} aria-disabled="true" key={id}><Icon size={15} /><span>{label}</span></span>
        : <NavLink key={id} to={agent ? to + '?agent=1' : to} end><Icon size={15} /><span>{label}</span>{id === 'notifications' && unread > 0 && <span className="child-tab-count" aria-label={`${unread} chưa đọc`}>{unread}</span>}</NavLink>)}
    </nav>
    <div className="child-route-content" key={active}>{children}</div>
  </div></main>;
}
