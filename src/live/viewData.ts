import type { PolicyDocument, Report, RequestRecord } from './types';
import { validTimePolicy } from '../state/store';

export function checkPolicy(document: PolicyDocument | null | undefined) {
  const time = document?.time;
  const web = document?.web;
  if (!document || !validTimePolicy(time) || !web
    || !Array.isArray(document.apps) || !document.apps.every(app => typeof app?.name === 'string'
      && Number.isFinite(app.limitMinutes) && typeof app.schedule?.start === 'string' && typeof app.schedule?.end === 'string')
    || !Array.isArray(web.rules) || !web.rules.every(rule => typeof rule?.hostname === 'string')
    || ![web.schoolDomains, web.approvedDomains, web.blockedCategories].every(list => Array.isArray(list) && list.every(item => typeof item === 'string'))) {
    throw new Error('Dữ liệu chính sách chưa hợp lệ. Hãy tải lại trước khi chỉnh sửa.');
  }
}

export function checkReport(report: Report) {
  if (!Array.isArray(report?.apps) || !report.apps.every(app => typeof app?.name === 'string' && Number.isFinite(app.seconds))
    || !Array.isArray(report.domains) || !report.domains.every(domain => typeof domain?.hostname === 'string')
    || !Array.isArray(report.chart) || !report.chart.every(point => typeof point?.label === 'string' && Number.isFinite(point.seconds))
    || !Array.isArray(report.events) || !report.events.every(event => typeof event?.type === 'string' && typeof event.subject === 'string')) {
    throw new Error('Dữ liệu báo cáo chưa hợp lệ. Vui lòng tải lại.');
  }
}

export function checkRequests(requests: RequestRecord[]) {
  if (!Array.isArray(requests) || !requests.every(item => typeof item?.id === 'string'
    && ['time', 'app', 'website'].includes(item.kind) && ['pending', 'approved', 'rejected'].includes(item.status))) {
    throw new Error('Danh sách yêu cầu chưa hợp lệ. Vui lòng tải lại.');
  }
}
