import { useState } from 'react';
import { DockItem, GlassDock, LiquidIconButton, LiquidSurface, LiquidTooltip } from '@liquefy-ui/react';
import { Bell, ChartNoAxesColumnIncreasing, ChevronRight, House, LayoutGrid, LogIn, MessageCircle, Monitor, PanelLeftClose, PanelLeftOpen, Settings2, ShieldCheck, UserRound, ArrowUpRight } from 'lucide-react';
import { PageBoundary } from '../components/PageBoundary';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useFamily as useDemo } from '../live/FamilyProvider';
import { FamilyManagerDialog } from '../live/FamilyManager';
import Brand from '../components/Brand';
import { StatusBadge } from '../components/ui';
import { NotificationsDialog } from '../components/NotificationsDialog';
import './parent-access.css';

const navigation = [
  { to: 'overview', label: 'Tổng quan', icon: House },
  { to: 'apps', label: 'Ứng dụng & Khung giờ', icon: LayoutGrid },
  { to: 'web-filter', label: 'Lọc web', icon: ShieldCheck },
  { to: 'reports', label: 'Báo cáo', icon: ChartNoAxesColumnIncreasing },
  { to: 'requests', label: 'Yêu cầu', icon: MessageCircle },
  { to: 'remote', label: 'Điều khiển từ xa', icon: Monitor },
  { to: 'profile', label: 'Hồ sơ', icon: UserRound },
];
const dock = [
  { to: 'overview', label: 'Tổng quan', icon: House },
  { to: 'device', label: 'Thiết bị', icon: Monitor },
  { to: 'requests', label: 'Yêu cầu', icon: Bell },
  { to: 'reports', label: 'Báo cáo', icon: ChartNoAxesColumnIncreasing },
  { to: 'profile', label: 'Cài đặt', icon: Settings2 },
];

const sidebarStorageKey = 'openguard-kids-sidebar-collapsed';

function readSidebarPreference() {
  try {
    return localStorage.getItem(sidebarStorageKey) === 'true';
  } catch {
    return false;
  }
}

function ParentSidebar({ name, pending, collapsed, onToggle, mode }: { name: string; pending: number; collapsed: boolean; onToggle: () => void; mode: 'demo' | 'live' }) {
  const label = collapsed ? 'Mở rộng thanh bên' : 'Thu gọn thanh bên';
  const ToggleIcon = collapsed ? PanelLeftOpen : PanelLeftClose;

  const profile = (
    <NavLink to="/parent/profile" className="profile-link" aria-label={`${name}, Phụ huynh`}>
      <span className="profile-avatar">{name.trim().split(/\s+/).at(-1)?.slice(0, 1) || 'M'}</span>
      <span className="sidebar-profile-copy"><b>{name}</b><small>Phụ huynh</small></span>
      <ChevronRight aria-hidden="true" />
    </NavLink>
  );

  return (
    <LiquidSurface
      className="desktop-sidebar"
      radius={28}
      interactive={false}
      role="complementary"
      aria-label="Thanh điều hướng phụ huynh"
    >
      <div className="sidebar-head">
        <Link to="/parent/overview" className="brand-link" aria-label="OpenGuard Kids"><Brand /></Link>
        <LiquidTooltip className="sidebar-toggle-tip" content={label} placement="right">
          <LiquidIconButton
            className="sidebar-toggle"
            shape="rounded"
            size="sm"
            label={label}
            aria-expanded={!collapsed}
            aria-controls="parent-navigation"
            onClick={onToggle}
          >
            <ToggleIcon aria-hidden="true" />
          </LiquidIconButton>
        </LiquidTooltip>
      </div>
      <div className="sidebar-section-label">KHÔNG GIAN GIA ĐÌNH</div>
      <nav id="parent-navigation" className="desktop-nav" aria-label="Điều hướng chính">
        {navigation.map(({ to, label: destination, icon: Icon }) => {
          const link = (
            <NavLink to={`/parent/${to}`} className="sidebar-nav-link" aria-label={destination} key={to}>
              <Icon aria-hidden="true" />
              <span className="sidebar-nav-label">{destination}</span>
              {to === 'requests' && pending > 0 && <span className="nav-counter" aria-hidden="true">{pending}</span>}
            </NavLink>
          );
          return collapsed ? <LiquidTooltip key={to} className="sidebar-link-tip" content={destination} placement="right">{link}</LiquidTooltip> : link;
        })}
      </nav>
      <div className="sidebar-bottom">
        <span className="demo-indicator"><i />{mode === 'demo' ? 'Chế độ demo' : 'Kết nối thật'}</span>
        {collapsed ? <LiquidTooltip className="sidebar-link-tip" content="Hồ sơ phụ huynh" placement="right">{profile}</LiquidTooltip> : profile}
      </div>
    </LiquidSurface>
  );
}

export default function ParentLayout() {
  const { state, actions, mode, connection } = useDemo();
  const location = useLocation();
  const navigate = useNavigate();
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [familyOpen, setFamilyOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(readSidebarPreference);
  const current = location.pathname.split('/').pop() || 'overview';
  const mobileCurrent = ['apps', 'web-filter', 'remote'].includes(current) ? 'device' : current;
  const pending = state.requests.filter(request => request.status === 'pending').length;
  const unread = state.notifications.filter(notification => !notification.read).length;
  function toggleSidebar() {
    const next = !sidebarCollapsed;
    setSidebarCollapsed(next);
    try {
      localStorage.setItem(sidebarStorageKey, String(next));
    } catch {
      // The sidebar still works for this session when storage is unavailable.
    }
  }

  return <div className="parent-app" data-sidebar={sidebarCollapsed ? 'collapsed' : 'expanded'}>
    <ParentSidebar name={state.parent.name} pending={pending} collapsed={sidebarCollapsed} onToggle={toggleSidebar} mode={mode} />
    <main className="parent-workspace"><div className="app-topbar"><div className="desktop-breadcrumb"><span className="breadcrumb-dot" />Gia đình an tâm<span>/</span>{mode === 'live' ? <button type="button" className="live-context-trigger" onClick={() => setFamilyOpen(true)}>{state.child.name}</button> : <b>{state.child.name}</b>}</div><Link to="/parent/overview" className="mobile-brand"><Brand compact />{mode === 'live' && <small className="mobile-demo-mode">Kết nối thật</small>}</Link><div className="topbar-actions">{mode === 'demo' ? <div className="parent-demo-access"><span className="parent-demo-label">Bản demo</span><Link to="/login" className="parent-login-cta"><LogIn size={16} aria-hidden="true" />Đăng nhập</Link></div> : <StatusBadge tone={state.device.online ? 'success' : 'neutral'}>{state.device.online ? 'Agent trực tuyến' : connection?.loaded?.device ? 'Agent ngoại tuyến' : 'Chưa ghép Agent'}</StatusBadge>}{mode === 'demo' && <Link to="/child" target="_blank" className="child-preview-link">Giao diện của con<ArrowUpRight size={14} /></Link>}<LiquidIconButton className="notification-trigger" shape="circle" label="Thông báo" onClick={() => { if (mode === 'live') navigate('/parent/requests'); else setNotificationsOpen(true); }}><Bell />{state.parent.notificationsEnabled && unread > 0 && <i />}</LiquidIconButton></div></div><div className="route-view" key={JSON.stringify([location.pathname, connection?.loaded?.child?.id, connection?.loaded?.device?.id])}><PageBoundary><Outlet context={{ openFamilyManager: () => setFamilyOpen(true) }} /></PageBoundary></div></main>
    <GlassDock className="mobile-dock" position="floating" label="Điều hướng trên điện thoại">{dock.map(({ to, label, icon: Icon }) => <DockItem key={to} label={label} active={mobileCurrent === to} onClick={() => navigate(`/parent/${to}`)} icon={<><Icon /><span>{label}</span>{to === 'requests' && pending > 0 && <i className="dock-dot" />}</>} />)}</GlassDock>
    <NotificationsDialog open={notificationsOpen} onClose={() => setNotificationsOpen(false)} notifications={state.notifications} onMarkRead={() => { void actions.markNotificationsRead(); }} />
    {mode === 'live' && <FamilyManagerDialog open={familyOpen} onClose={() => setFamilyOpen(false)} />}
    {mode === 'live' && connection?.error && <div role="alert" className="live-status-error"><span>{connection.error}</span><button type="button" aria-label="Đóng thông báo lỗi" onClick={connection.dismissError}>×</button></div>}
  </div>;
}
