/** Display only. The Service's seconds and quota calculation stay unchanged. */
export function remainingTime(seconds: number | null | undefined) {
  const minutes = typeof seconds === 'number' && Number.isFinite(seconds)
    ? Math.floor(Math.max(0, seconds) / 60) : null;
  const hours = minutes === null ? 0 : Math.floor(minutes / 60);
  const remainder = minutes === null ? 0 : minutes % 60;
  return {
    minutes, hours, remainder,
    label: minutes === null ? 'Chưa có dữ liệu' : hours
      ? `${hours} giờ${remainder ? ` ${remainder} phút` : ''}` : `${remainder} phút`,
  };
}

export function cloudConnection(status?: { online: boolean; last_sync: string | null; network_error?: string | null }) {
  const synced = !!status?.last_sync && Number.isFinite(Date.parse(status.last_sync));
  if (status?.online && synced) return 'Đã đồng bộ chính sách';
  if (status?.online) return 'Cloud chưa xác minh';
  if (synced) return 'Cloud ngoại tuyến';
  return status?.network_error ? 'Chưa kết nối Cloud' : 'Cloud chưa xác minh';
}

export interface DnsStatus {
  state?: string;
  error?: string | null;
  route?: string;
  listener_ready?: boolean;
  system_path_verified?: boolean;
  browser_doh?: Record<string, string>;
}

export function dnsProtection(status?: DnsStatus) {
  if (status?.state === 'active' && status.listener_ready && status.system_path_verified && status.route === 'configured') {
    const browsers = Object.values(status.browser_doh ?? {});
    return browsers.includes('possible')
      ? 'Đang lọc qua DNS Windows. Secure DNS có thể đi ngoài Proxy.'
      : 'Đang lọc qua DNS Windows. Chưa kiểm chứng đường DNS của trình duyệt.';
  }
  if (status?.state === 'forwarding' && status.system_path_verified) return 'DNS Windows qua Proxy. Chưa áp dụng quy tắc chặn web.';
  if (status?.error === 'port_unavailable') return 'DNS chưa bảo vệ: cổng 53 đang bận hoặc bị từ chối.';
  if (status?.error === 'restore_failed') return 'DNS lỗi khôi phục; cần phụ huynh kiểm tra cấu hình.';
  if (status?.error === 'upstream_unavailable') return 'DNS chưa bảo vệ: Proxy chưa phân giải được qua máy chủ DNS.';
  if (status?.state === 'error') return 'DNS Filtering đang lỗi; chưa xác minh bảo vệ.';
  if (status?.state === 'suspended') return 'Lọc DNS đã dừng.';
  if (status?.state === 'checking') return 'Đang kiểm tra Proxy và đường DNS của Windows.';
  if (status?.state === 'bypassed') return 'DNS chưa bảo vệ: còn đường DNS ngoài Proxy.';
  return 'DNS Filtering chưa kích hoạt hoặc chưa được xác minh.';
}
