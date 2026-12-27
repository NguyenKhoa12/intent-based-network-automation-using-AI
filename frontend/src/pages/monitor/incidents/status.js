import { fmtDuration } from '../../../utils/format'

// Giây -> ngày
const day = (sec) => new Date(sec * 1000).toLocaleDateString('vi-VN')
// Giây -> giờ:phút:giây
const clock = (sec) => new Date(sec * 1000).toLocaleTimeString('vi-VN')

export const STATE = {
  open: { label: 'Đang mở', badge: 'badge-danger' },
  handling: { label: 'Đang xử lý', badge: 'badge-primary' },
  resolved: { label: 'Đã xử lý', badge: 'badge-success' },
}

// Người đảm nhiệm cảnh báo: người được giao, chưa giao thì người đã xác nhận; chưa ai nhận thì null
export function handlerOf(a) {
  return a.assignee || a.ack_by || null
}

// Trạng thái một cảnh báo: đã xử lý / đang xử lý (đã có người đảm nhiệm) / đang mở (chưa ai nhận)
export function alertState(a) {
  if (a.resolved_at) return STATE.resolved
  return handlerOf(a) ? STATE.handling : STATE.open
}

// Cảnh báo đầu tiên của sự cố có người đảm nhiệm, ưu tiên cảnh báo gốc
export function ownerAlert(i) {
  return [i.root, ...i.children].find(handlerOf) ?? null
}

// Khoảng thời gian dễ đọc (giây): từ 1 ngày trở lên ghi theo ngày + giờ
export function spanText(sec) {
  const s = Math.max(0, Math.round(sec))
  if (s < 86400) return fmtDuration(s * 1000)
  const h = Math.floor((s % 86400) / 3600)
  return `${Math.floor(s / 86400)} ngày` + (h ? ` ${h} giờ` : '')
}

// Thời gian của sự cố: ngày · giờ bắt đầu → giờ kết thúc (khác ngày thì ghi cả ngày) và thời lượng; chưa xong thì tính tới now
export function incidentWhen(i, now) {
  const from = `${day(i.start)} · ${clock(i.start)}`
  if (!i.end) return { range: `${from} → nay`, span: `đã ${spanText(now - i.start)}` }
  const to = day(i.end) === day(i.start) ? clock(i.end) : `${day(i.end)} · ${clock(i.end)}`
  return { range: `${from} → ${to}`, span: spanText(i.end - i.start) }
}

// Trạng thái sự cố: hết mọi cảnh báo là đã xử lý; còn cảnh báo và đã có người đảm nhiệm là đang xử lý; chưa ai nhận là đang mở
export function incidentState(i) {
  if (i.status !== 'open') return STATE.resolved
  return ownerAlert(i) ? STATE.handling : STATE.open
}
