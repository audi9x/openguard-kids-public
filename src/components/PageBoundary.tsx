import { Component, type ReactNode } from 'react';

export class PageBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() { return { failed: true }; }

  render() {
    if (!this.state.failed) return this.props.children;
    return <section role="alert" className="account-panel">
      <h2>Chưa hiển thị được nội dung</h2>
      <p>Hãy tải lại trang để nhận dữ liệu mới nhất. Các thay đổi chưa lưu cần được nhập lại.</p>
      <button type="button" onClick={() => window.location.reload()}>Tải lại trang</button>
    </section>;
  }
}
