export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public retryAfterSeconds?: number) { super(message); }
}

export class FamilyApi {
  private csrf = '';
  onExpired: (() => void) | undefined;

  setCsrf(value: string) { this.csrf = value; }

  async request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
    const headers = new Headers({ Accept: 'application/json' });
    if (body !== undefined) headers.set('Content-Type', 'application/json');
    if (method !== 'GET' && this.csrf) headers.set('X-CSRF-Token', this.csrf);
    let response: Response;
    try {
      response = await fetch(`/api${path}`, {
        method, headers, credentials: 'same-origin', cache: 'no-store',
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: AbortSignal.timeout(15000),
      });
    } catch {
      throw new ApiError(0, 'connection_failed', 'Chưa kết nối được máy chủ. Kiểm tra Supabase local và thử lại.');
    }
    let value: unknown;
    try { value = await response.json(); }
    catch { throw new ApiError(response.status, 'invalid_response', 'Máy chủ chưa trả về dữ liệu hợp lệ.'); }
    if (!response.ok) {
      const detail = typeof value === 'object' && value !== null && 'error' in value ? value.error : undefined;
      const error = typeof detail === 'object' && detail !== null ? detail as Record<string, unknown> : {};
      if (response.status === 401 && !path.startsWith('/auth/')) this.onExpired?.();
      const bodyRetry = typeof error.retry_after_seconds === 'number' ? error.retry_after_seconds : Number(response.headers.get('Retry-After'));
      const retry = Number.isFinite(bodyRetry) && bodyRetry > 0 && bodyRetry <= 86400 ? Math.ceil(bodyRetry) : undefined;
      throw new ApiError(response.status, typeof error.code === 'string' ? error.code : 'request_failed', typeof error.message === 'string' ? error.message : 'Chưa thực hiện được yêu cầu. Vui lòng thử lại.', retry);
    }
    return value as T;
  }
}
