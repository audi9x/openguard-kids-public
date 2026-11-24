import { useRef, useState } from 'react';
import { LiquidDialog } from '@liquefy-ui/react';
import { Button, EmptyState, Pager } from './ui';
import { fullDate, shortTime } from '../lib/format';
import type { DemoNotification } from '../state/types';

const pageSize = 3;

export function NotificationsDialog({ open, onClose, notifications, onMarkRead }: {
  open: boolean;
  onClose: () => void;
  notifications: DemoNotification[];
  onMarkRead: () => void;
}) {
  const [page, setPage] = useState(1);
  const scrollArea = useRef<HTMLDivElement>(null);
  const pageCount = Math.max(1, Math.ceil(notifications.length / pageSize));
  const current = Math.min(page, pageCount);
  const notices = notifications.slice((current - 1) * pageSize, current * pageSize);

  function close() {
    setPage(1);
    onClose();
  }

  function changePage(next: number) {
    setPage(next);
    if (scrollArea.current) scrollArea.current.scrollTop = 0;
  }

  return (
    <LiquidDialog
      className="notification-dialog"
      title="Thông báo của gia đình"
      description="Những cập nhật mới nhất về hoạt động của con."
      closeLabel="Đóng hộp thoại thông báo"
      open={open}
      onOpenChange={next => { if (!next) close(); }}
    >
      <div className="notification-scroll" ref={scrollArea}>
        {notices.length ? (
          <ul className="notification-list" aria-label="Danh sách thông báo">
            {notices.map(notification => (
              <li className="notification-item" key={notification.id}>
                <span className={`notification-state${notification.read ? ' read' : ''}`} aria-hidden="true" />
                <div>
                  <strong>{notification.title}</strong>
                  <p>{notification.message}</p>
                  <div className="notification-meta">
                    <time dateTime={notification.createdAt}>{shortTime(notification.createdAt)} · {fullDate(notification.createdAt)}</time>
                    <span>{notification.read ? 'Đã đọc' : 'Chưa đọc'}</span>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        ) : <EmptyState title="Mọi thứ đều ổn" description="Chưa có thông báo mới." />}
      </div>
      <footer className="notification-footer">
        <Pager page={current} total={notifications.length} pageSize={pageSize} onChange={changePage} />
        <div className="dialog-actions">
          <Button tone="quiet" disabled={!notifications.some(notification => !notification.read)} onClick={() => { onMarkRead(); close(); }}>Đánh dấu đã đọc</Button>
          <Button onClick={close}>Đóng</Button>
        </div>
      </footer>
    </LiquidDialog>
  );
}
