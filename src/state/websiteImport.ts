import type { WebPolicy, WebsiteRule } from './types';

export const WEBSITE_IMPORT_MAX_BYTES = 256 * 1024;
export const WEBSITE_IMPORT_MAX_ROWS = 1000;
export const WEBSITE_RULE_MAX_COUNT = 2000;
export const WEBSITE_IMPORT_TEMPLATE = 'domain\nfacebook.com\ntiktok.com\nyoutube.com\n';

export type WebsiteImportStatus = 'valid' | 'duplicate' | 'invalid' | 'protected';
export interface WebsiteImportRow {
  line: number;
  hostname: string | null;
  status: WebsiteImportStatus;
  message: string;
}
export interface WebsiteImportPreview {
  rows: WebsiteImportRow[];
  hostnames: string[];
  valid: number;
  duplicate: number;
  invalid: number;
  protected: number;
}

/** Accept HTTP(S) URLs, but retain only a canonical public hostname. */
export function normalizeImportHostname(input: string): string | null {
  const value = input.trim();
  if (!value || /\s|\\/.test(value) || [...value].some(character => character.charCodeAt(0) <= 31 || character.charCodeAt(0) === 127)) return null;
  try {
    const url = new URL(/^[a-z][a-z\d+.-]*:\/\//i.test(value) ? value : `https://${value}`);
    const hostname = url.hostname.toLowerCase().replace(/^www\./, '').replace(/\.$/, '');
    const labels = hostname.split('.');
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password
      || hostname.length > 253 || labels.length < 2
      || labels.some(label => !/^[a-z\d](?:[a-z\d-]{0,61}[a-z\d])?$/.test(label))
      || !/[a-z]/.test(labels.at(-1) ?? '')) return null;
    return hostname;
  } catch { return null; }
}

export function protectedImportHostname(hostname: string, policy: WebPolicy): boolean {
  return ['tongdai111.vn', ...policy.schoolDomains].some(domain => hostname === domain || hostname.endsWith(`.${domain}`))
    || policy.approvedDomains.includes(hostname);
}

export function checkWebsiteImportFile(file: { name: string; size: number }): 'csv' | 'txt' {
  const extension = file.name.toLowerCase().split('.').at(-1);
  if (extension !== 'csv' && extension !== 'txt') throw new Error('Chỉ hỗ trợ file .csv hoặc .txt.');
  if (file.size === 0) throw new Error('File đang trống. Hãy thêm ít nhất một tên miền.');
  if (file.size > WEBSITE_IMPORT_MAX_BYTES) throw new Error('File vượt quá 256 KB. Hãy chia nhỏ danh sách.');
  return extension;
}

// The documented format has one field per physical line. Quoted one-field CSV
// is accepted; additional columns or multiline fields are reported at that line.
function csvValue(line: string): string | null {
  const value = line.trim();
  if (value.startsWith('"')) {
    if (!/^"(?:[^"]|"")*"$/.test(value)) return null;
    return value.slice(1, -1).replace(/""/g, '"');
  }
  return /[,"]/.test(value) ? null : value;
}

export function previewWebsiteImport(
  text: string,
  format: 'csv' | 'txt',
  existing: Pick<WebsiteRule, 'hostname'>[],
  policy: WebPolicy,
): WebsiteImportPreview {
  if (new TextEncoder().encode(text).byteLength > WEBSITE_IMPORT_MAX_BYTES) throw new Error('File vượt quá 256 KB. Hãy chia nhỏ danh sách.');
  if (text.includes('\u0000') || text.includes('\ufffd')) throw new Error('Không đọc được file UTF-8. Hãy lưu lại file bằng UTF-8.');
  const lines = text.replace(/^\ufeff/, '').split(/\r\n|\n|\r/);
  const entries = lines.map((value, index) => ({ value, line: index + 1 })).filter(entry => entry.value.trim());
  if (format === 'csv' && entries.length && csvValue(entries[0].value)?.trim().toLowerCase() === 'domain') entries.shift();
  if (!entries.length) throw new Error('File chưa có tên miền. Mỗi dòng cần một tên miền.');
  if (entries.length > WEBSITE_IMPORT_MAX_ROWS) throw new Error('Mỗi lần chỉ nhập tối đa 1.000 dòng. Hãy chia nhỏ danh sách.');
  const seen = new Set(existing.map(rule => normalizeImportHostname(rule.hostname) ?? rule.hostname));
  const rows: WebsiteImportRow[] = entries.map(({ value, line }) => {
    const field = format === 'csv' ? csvValue(value) : value;
    const hostname = field === null ? null : normalizeImportHostname(field);
    if (!hostname) return { line, hostname: null, status: 'invalid', message: field === null ? 'CSV chỉ được có một cột domain; không dùng nhiều dòng cho một ô.' : 'Tên miền hoặc URL HTTP(S) không hợp lệ.' };
    if (protectedImportHostname(hostname, policy)) return { line, hostname, status: 'protected', message: 'Được miễn chặn: Tổng đài 111, trường học hoặc ngoại lệ đã duyệt.' };
    if (seen.has(hostname)) return { line, hostname, status: 'duplicate', message: 'Trùng trong file hoặc đã có trong bộ lọc.' };
    seen.add(hostname);
    return { line, hostname, status: 'valid', message: 'Sẽ thêm quy tắc chặn.' };
  });
  const hostnames = rows.filter(row => row.status === 'valid').map(row => row.hostname!);
  return {
    rows, hostnames, valid: hostnames.length,
    duplicate: rows.filter(row => row.status === 'duplicate').length,
    invalid: rows.filter(row => row.status === 'invalid').length,
    protected: rows.filter(row => row.status === 'protected').length,
  };
}

/** Revalidate the entire confirmed batch against the latest policy before any write. */
export function validateWebsiteImportBatch(hostnames: string[], existing: Pick<WebsiteRule, 'hostname'>[], policy: WebPolicy): void {
  if (!hostnames.length || hostnames.length > WEBSITE_IMPORT_MAX_ROWS) throw new Error('Danh sách cần có từ 1 đến 1.000 tên miền.');
  if (existing.length + hostnames.length > WEBSITE_RULE_MAX_COUNT) throw new Error('Bộ lọc chỉ lưu tối đa 2.000 website. Hãy giảm số dòng hoặc xóa quy tắc cũ.');
  const seen = new Set(existing.map(rule => normalizeImportHostname(rule.hostname) ?? rule.hostname));
  for (const hostname of hostnames) {
    if (normalizeImportHostname(hostname) !== hostname || protectedImportHostname(hostname, policy) || seen.has(hostname)) {
      throw new Error('Danh sách hoặc ngoại lệ đã thay đổi. Hãy xem trước lại; chưa thêm dòng nào trong lần xác nhận này.');
    }
    seen.add(hostname);
  }
}
