import { useSyncExternalStore } from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { LiquefyProvider, LiquidToastProvider } from '@liquefy-ui/react';
import '@fontsource-variable/inter';
import './styles/app.css';
import ParentLayout from './layouts/ParentLayout';
import Overview from './pages/Overview';
import Apps from './pages/Apps';
import WebFilter from './pages/WebFilter';
import Reports from './pages/Reports';
import Requests from './pages/Requests';
import Remote from './pages/Remote';
import Profile from './pages/Profile';
import Device from './pages/Device';
import Child from './pages/Child';
import { Button, EmptyState } from './components/ui';
import { FamilyProvider } from './live/FamilyProvider';
import AuthPage from './live/AuthPage';
import { ParentGate } from './live/FamilyManager';
import { PageBoundary } from './components/PageBoundary';

function subscribeMotion(listener: () => void) { const query = matchMedia('(prefers-reduced-motion: reduce)'); query.addEventListener('change', listener); return () => query.removeEventListener('change', listener); }
function NotFound() { return <div className="not-found"><EmptyState title="Không tìm thấy trang này" description="Bạn có thể quay về không gian gia đình." /><Button onClick={() => { window.location.href = '/parent/overview'; }}>Về Tổng quan</Button></div>; }
function App() {
  const reduced = useSyncExternalStore(subscribeMotion, () => matchMedia('(prefers-reduced-motion: reduce)').matches, () => true);
  return <LiquefyProvider className="og-theme" theme="light" tint="#158266" frost={16} veil={.85} intensity={.18} motion={!reduced} webgl={false} lens={false} glow={false} shimmer={false} sparkle={false} ripple={false} wobbliness={0}>
    <LiquidToastProvider placement="top-right"><FamilyProvider><BrowserRouter><Routes>
      <Route path="/" element={<Navigate to="/parent/overview" replace />} />
      <Route path="/login" element={<AuthPage />} />
      <Route path="/parent" element={<ParentGate><ParentLayout /></ParentGate>}>
        <Route index element={<Navigate to="overview" replace />} />
        <Route path="overview" element={<Overview />} /><Route path="apps" element={<Apps />} />
        <Route path="web-filter" element={<WebFilter />} /><Route path="reports" element={<Reports />} />
        <Route path="requests" element={<Requests />} /><Route path="remote" element={<Remote />} />
        <Route path="profile" element={<Profile />} /><Route path="device" element={<Device />} />
      </Route>
      <Route path="/child/*" element={<Child />} /><Route path="*" element={<NotFound />} />
    </Routes></BrowserRouter></FamilyProvider></LiquidToastProvider>
  </LiquefyProvider>;
}

ReactDOM.createRoot(document.getElementById('root')!).render(<PageBoundary><App /></PageBoundary>);
