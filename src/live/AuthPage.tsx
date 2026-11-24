import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { LiquidTextField } from '@liquefy-ui/react';
import { Eye, EyeOff } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import Brand from '../components/Brand';
import { Button, Panel } from '../components/ui';
import { useFamilyConnection } from './FamilyProvider';
import { ApiError } from './api';
import './live.css';

export default function AuthPage() {
  const connection = useFamilyConnection();
  const enterLogin = useRef(connection.leaveDemo);
  const navigate = useNavigate();
  const [registering, setRegistering] = useState(false);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [passwordVisible, setPasswordVisible] = useState(false);
  const passwordInput = useRef<HTMLInputElement>(null);
  const passwordSelection = useRef<{ start: number; end: number; direction: 'forward' | 'backward' | 'none' } | null>(null);
  const [error, setError] = useState('');
  const [blockedUntil, setBlockedUntil] = useState(0);
  const [blockedEmail, setBlockedEmail] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now);
  const remaining = !registering && (blockedEmail === null || blockedEmail === email.trim().toLowerCase())
    ? Math.max(0, Math.ceil((blockedUntil - now) / 1000)) : 0;
  useEffect(() => {
    // Apply login intent once on page entry, not when the demo button below
    // changes mode immediately before navigating away from this page.
    enterLogin.current();
  }, []);
  useEffect(() => {
    if (connection.mode === 'live' && connection.status === 'ready' && connection.account && !connection.busy) {
      navigate('/parent/overview', { replace: true });
    }
  }, [connection.mode, connection.status, connection.account, connection.busy, navigate]);
  useLayoutEffect(() => {
    const selection = passwordSelection.current;
    if (selection && passwordInput.current) {
      passwordInput.current.setSelectionRange(selection.start, selection.end, selection.direction);
      passwordSelection.current = null;
    }
  }, [passwordVisible]);
  useEffect(() => {
    if (!blockedUntil) return;
    const timer = window.setInterval(() => {
      const current = Date.now();
      setNow(current);
      if (current >= blockedUntil) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [blockedUntil]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (remaining > 0) return;
    setError('');
    if (password.length < 10) { setError('Mật khẩu cần ít nhất 10 ký tự.'); return; }
    try {
      await connection.authenticate(registering ? 'register' : 'login', { email: email.trim(), password, ...(registering ? { name: name.trim() } : {}) });
      setPassword('');
      setPasswordVisible(false);
      navigate('/parent/overview', { replace: true });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Chưa đăng nhập được. Vui lòng thử lại.');
      if (reason instanceof ApiError && reason.status === 429 && reason.retryAfterSeconds) {
        const current = Date.now();
        setNow(current);
        setBlockedEmail(reason.code === 'login_locked' || reason.code === 'login_busy' ? email.trim().toLowerCase() : null);
        setBlockedUntil(current + reason.retryAfterSeconds * 1000);
      }
    }
  }

  async function demo() {
    try { await connection.enterDemo(); navigate('/parent/overview', { replace: true }); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Chưa chuyển chế độ được.'); }
  }

  function togglePassword() {
    const input = passwordInput.current;
    if (input) passwordSelection.current = {
      start: input.selectionStart ?? password.length,
      end: input.selectionEnd ?? password.length,
      direction: input.selectionDirection ?? 'none',
    };
    setPasswordVisible(value => !value);
  }

  return <main className="account-screen">
    <Panel glass className="account-panel">
      <Link to="/login" className="account-brand"><Brand /></Link>
      <h1>{registering ? 'Tạo không gian gia đình' : 'Chào mừng bố mẹ trở lại'}</h1>
      <p className="account-intro">Kết nối tài khoản để quản lý chính sách và thiết bị đã ghép.</p>
      <form onSubmit={submit} className="account-form">
        {registering && <LiquidTextField label="Tên phụ huynh" autoComplete="name" required minLength={2} maxLength={60} value={name} onChange={event => setName(event.target.value)} />}
        <LiquidTextField label="Email" type="email" autoComplete="email" required maxLength={120} value={email} onChange={event => { setEmail(event.target.value); setError(''); connection.dismissError(); }} />
        <LiquidTextField ref={passwordInput} id="account-password" label="Mật khẩu" type={passwordVisible ? 'text' : 'password'} autoComplete={registering ? 'new-password' : 'current-password'} minLength={10} required value={password} onChange={event => setPassword(event.target.value)} hint="Ít nhất 10 ký tự." endAdornment={<button type="button" className="account-password-toggle" aria-label={passwordVisible ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'} aria-pressed={passwordVisible} aria-controls="account-password" disabled={connection.busy} onPointerDown={event => event.preventDefault()} onClick={togglePassword}>{passwordVisible ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}</button>} />
        {(error || connection.error) && <p className="account-error" role="alert">{error || connection.error}</p>}
        {remaining > 0 && <p className="account-error" role="status" aria-live="polite">Vui lòng thử lại sau {Math.floor(remaining / 60).toString().padStart(2, '0')}:{(remaining % 60).toString().padStart(2, '0')}.</p>}
        <Button type="submit" disabled={connection.busy || remaining > 0}>{connection.busy ? 'Đang xử lý…' : registering ? 'Tạo tài khoản' : 'Đăng nhập'}</Button>
      </form>
      <div className="account-secondary">
        <Button tone="quiet" disabled={connection.busy} onClick={() => { setRegistering(value => !value); setPasswordVisible(false); setError(''); connection.dismissError(); }}>{registering ? 'Đã có tài khoản' : 'Tạo tài khoản mới'}</Button>
        <Button tone="quiet" disabled={connection.busy} onClick={demo}>Xem bản demo</Button>
      </div>
      <p className="account-footnote">Tài khoản và dữ liệu kết nối thật được lưu trên Supabase. Bản demo sử dụng dữ liệu riêng trong trình duyệt.</p>
    </Panel>
  </main>;
}
