import { useCallback, useSyncExternalStore } from 'react'
import { askConfirm } from '../components/ui/askConfirm'
import { del, post, put, request } from './http'

// Tham số query network
const q = (network) => `network=${encodeURIComponent(network)}`

// Gửi thay đổi intent; máy chủ đòi xác nhận (409 kèm confirm) thì hỏi người dùng rồi mới gửi lại
export async function confirmable(send, confirmed = false) {
  try {
    return await send(confirmed)
  } catch (e) {
    if (confirmed || e.status !== 409 || !e.data?.confirm?.length) throw e
    if (!(await askConfirm(e.data.confirm))) throw new Error('Chưa xác nhận nên chưa thay đổi gì.', { cause: e })
    return send(true)
  }
}

// Xem trước; parsed: cách hiểu người dùng đã chọn (không hỏi lại bộ hiểu câu)
export const previewIntent = (text, network, id, chosen = false, parsed = null) =>
  post('/api/intents/preview', { text, network, id, chosen, parsed })
// Người dùng bấm một đề xuất cách sửa: gửi đặc trưng các đề xuất đang hiện + vị trí được bấm (bộ xếp hạng học từ đây)
export const fixChoice = (network, fixes, chosen) =>
  post('/api/intents/fix-choice', { network, chosen, shown: fixes.map(({ kinds, changes, op, data }) => ({ kinds, changes, op, data })) })
// Tạo intent từ câu, có thể áp dụng ngay
export const createIntent = (text, network, apply = true, extra = {}) =>
  confirmable((confirmed) => post('/api/intents', { text, network, apply, ...extra, confirmed }), extra.confirmed)
// Gợi ý intent tiếp theo / hoàn thành câu đang gõ
export const suggestIntents = (network, q = '') => request(`/api/intents/suggest?${new URLSearchParams({ network, q })}`)
// DX02 (mở rộng): mức giới hạn băng thông gợi ý theo p95 lưu lượng thực tế của các host
export const getRateHint = (network, hosts) => request(`/api/intents/rate-hint?${new URLSearchParams({ network, hosts: hosts.join(',') })}`)
// Sửa intent, mặc định áp dụng ngay
export const updateIntent = (id, network, body) =>
  confirmable((confirmed) => put(`/api/intents/${id}?${q(network)}`, { apply: true, ...body, confirmed }), body.confirmed)
// Xóa intent
export const deleteIntent = (id, network) =>
  confirmable((confirmed) => del(`/api/intents/${id}?${q(network)}${confirmed ? '&confirmed=true' : ''}`))
// Áp dụng / kiểm chứng luôn làm trên MẠNG ĐANG CHẠY (với cấu hình của chính mạng đó)
export const applyIntents = () => post('/api/intents/apply')
// Hai máy có liên lạc được không theo cấu hình đang triển khai (máy chủ tính bằng tường lửa vùng, VLAN / LAN và intent)
export const checkReach = (network, a, b) => request(`/api/assurance/reach?${new URLSearchParams({ network, a, b })}`)
// Kiểm chứng các intent (bỏ trống là tất cả)
export const verifyIntents = (ids) => post('/api/intents/verify', { ids: ids ?? null })
// File khai báo intent: xem trước (không lưu), nhập (một thay đổi, qua bước duyệt), xuất bộ intent hiện tại, file mẫu
export const previewIntentFile = (network, content, filename) => post('/api/intents/file/preview', { network, content, filename })
// Nhập các mục đã xem trước của file khai báo
export const importIntentFile = (network, items, mode, filename, apply = true, agreed = false) =>
  confirmable((confirmed) => post('/api/intents/file', { network, items, mode, filename, apply, confirmed }), agreed)
// Xuất bộ intent hiện tại thành file YAML / JSON
export const exportIntentFile = (network, format = 'yaml') => request(`/api/intents/file?${q(network)}&format=${format}`)
// File khai báo mẫu
export const getIntentFileSample = () => request('/api/intents/file/sample')

// Bước phê duyệt đang bật thì tạo / sửa / xóa / sao chép / quay lại chỉ gửi yêu cầu
export const pendingNote = (r) =>
  r?.pending ? `Đã gửi yêu cầu phê duyệt #${r.request.id}: chờ duyệt rồi mới lưu thành phiên bản và triển khai` : null

// Lời báo khi bản vừa triển khai không đạt kiểm chứng, null nếu đạt
export const rollbackNote = (r) =>
  !r?.rollback ? null
    : r.rollback.done ? `Phiên bản #${r.revision} không đạt kiểm chứng sau triển khai — đã tự quay lại bản trước`
      : `Phiên bản #${r.revision} không đạt kiểm chứng sau triển khai và không tự quay lại được: ${r.rollback.error}`

// Danh sách yêu cầu phê duyệt theo mạng / trạng thái
export function listApprovals(network, status) {
  const params = new URLSearchParams(Object.entries({ network, status }).filter(([, v]) => v))
  return request('/api/approvals' + (params.toString() ? `?${params}` : ''))
}
// Duyệt yêu cầu thay đổi
export const approveRequest = (id) => post(`/api/approvals/${id}/approve`)
// Từ chối yêu cầu thay đổi kèm ghi chú
export const rejectRequest = (id, note) => post(`/api/approvals/${id}/reject`, { note: note || null })
// Người gửi ghi hoặc sửa lý do của yêu cầu đang chờ
export const setRequestReason = (id, reason) => put(`/api/approvals/${id}/reason`, { reason })
// Bật / tắt bắt buộc phê duyệt
export const setApprovalRequired = (on) => put('/api/approvals', { required: on })

// Đối chiếu ngay (chỉ phát hiện, không tự sửa)
export const checkAssurance = () => post('/api/assurance/check')
// Bật / tắt tự khắc phục lệch cấu hình
export const setAutoFix = (on) => put('/api/assurance', { auto_fix: on })
// Lịch sử kiểm chứng
export const listVerifyRuns = (network, limit = 20) =>
  request(`/api/assurance/verify-runs?limit=${limit}` + (network ? `&${q(network)}` : ''))
export const VERIFY_TRIGGERS = { deploy: 'Sau triển khai', manual: 'Bấm tay', periodic: 'Định kỳ', sdwan: 'Sau chuyển đường', change: 'Nền, sau thay đổi' }

// Danh sách phiên bản cấu hình
export const listRevisions = (network) => request('/api/revisions' + (network ? `?${q(network)}` : ''))
// Chi tiết một phiên bản cấu hình
export const getRevision = (id) => request(`/api/revisions/${id}`)
// Quay lại một phiên bản cấu hình
export const rollbackRevision = (id) =>
  confirmable((confirmed) => post(`/api/revisions/${id}/rollback${confirmed ? '?confirmed=true' : ''}`))

// Nhật ký thao tác theo bộ lọc
export function listAudit(filters = {}) {
  const params = new URLSearchParams(Object.entries(filters).filter(([, v]) => v !== '' && v != null))
  return request('/api/audit' + (params.toString() ? `?${params}` : ''))
}
// Danh sách phiên đăng nhập
export const listSessions = () => request('/api/audit/sessions')

const INTERVAL = 5000
const stores = new Map()

// Kho dữ liệu intent của một mạng (tạo nếu chưa có)
function entry(key) {
  if (!stores.has(key)) stores.set(key, { data: null, listeners: new Set(), timer: null })
  return stores.get(key)
}

// Tải dữ liệu intent của mạng và báo cho các trang đang xem
async function load(key) {
  const e = entry(key)
  try {
    e.data = await request('/api/intents' + (key ? `?${q(key)}` : ''))
  } catch (err) {
    e.data = { ...(e.data ?? { intents: [], vlans: [], networks: [], network: {} }), error: err.message }
    if (!e.data.network_key) setTimeout(() => e.listeners.size && load(key), 1500)
  }
  e.listeners.forEach((l) => l())
  return e.data
}

// Hỏi lại mọi mạng đang được dùng (gọi sau mỗi thay đổi)
export function refreshIntents() {
  return Promise.all([...stores.entries()].filter(([, e]) => e.listeners.size).map(([k]) => load(k)))
}

// Mã mạng đang chạy
export function useNetworkKey() {
  return useIntents('')?.network_key ?? ''
}

// Dữ liệu intent của mạng, tự làm mới định kỳ khi có trang đang xem
export function useIntents(network = '') {
  const key = network || ''
  const subscribe = useCallback(
    (listener) => {
      const e = entry(key)
      e.listeners.add(listener)
      if (e.listeners.size === 1) {
        load(key)
        e.timer = setInterval(() => load(key), INTERVAL)
      }
      return () => {
        e.listeners.delete(listener)
        if (e.listeners.size === 0) {
          clearInterval(e.timer)
          e.timer = null
        }
      }
    },
    [key],
  )
  return useSyncExternalStore(subscribe, () => entry(key).data)
}

export const INTENT_STATUS = {
  applied: { label: 'Đã áp dụng', badge: 'badge-success' },
  failed: { label: 'Lỗi áp dụng', badge: 'badge-danger' },
  not_applied: { label: 'Chưa áp dụng', badge: 'badge-warning' },
  disabled: { label: 'Đang tắt', badge: '' },
}

export const COMPLIANCE = {
  compliant: { label: 'Tuân thủ', badge: 'badge-success' },
  degraded: { label: 'Suy giảm', badge: 'badge-warning' },
  violated: { label: 'Vi phạm', badge: 'badge-danger' },
  unverified: { label: 'Chưa kiểm chứng', badge: '' },
  unknown: { label: 'Chưa đánh giá', badge: '' },
}
export const SEVERITY_BADGE = { high: 'badge-danger', medium: 'badge-warning', low: '' }
