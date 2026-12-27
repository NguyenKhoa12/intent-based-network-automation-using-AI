import { getToken } from '../auth/authService'
import { del, post, put, request } from './http'
import { confirmable } from './intents'

// Chuỗi query từ các tham số khác rỗng
const q = (params) => {
  const p = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v != null && v !== false))
  return p.toString() ? `?${p}` : ''
}

// Thông tin tài khoản đang đăng nhập
export const getMe = () => request('/api/auth/me')
// Sửa thông tin cá nhân
export const updateMe = (body) => put('/api/auth/me', body)
// Ảnh đại diện: gửi thẳng file ảnh trong thân yêu cầu (GIF giữ nguyên, ảnh khác đã cắt vuông và thu nhỏ)
export const uploadAvatar = (blob) =>
  request('/api/auth/me/avatar', { method: 'PUT', headers: { 'Content-Type': blob.type || 'application/octet-stream' }, body: blob })
// Gỡ ảnh đại diện của mình
export const removeMyAvatar = () => del('/api/auth/me/avatar')
// Đổi mật khẩu
export const changePassword = (current, next) => post('/api/auth/password', { current, next })
// Bảng phân quyền
export const getPermissionMatrix = () => request('/api/auth/permissions')

// API token (northbound): chuỗi bí mật chỉ trả về MỘT lần lúc tạo
export const listTokens = (all = false) => request('/api/auth/tokens' + q({ all }))
// Tạo API token
export const createToken = (name, days, readOnly) => post('/api/auth/tokens', { name, days: days || null, readOnly })
// Thu hồi API token
export const revokeToken = (id) => del(`/api/auth/tokens/${id}`)

// Danh sách người dùng
export const listUsers = () => request('/api/users')
// Danh bạ tài khoản để chọn người xử lý
export const userDirectory = () => request('/api/users/directory')
// Phiên bản ảnh đại diện của các tài khoản
export const avatarVersions = () => request('/api/users/avatars')
// Gỡ ảnh đại diện của người dùng
export const removeUserAvatar = (username) => del(`/api/users/${encodeURIComponent(username)}/avatar`)
// Tạo người dùng
export const createUser = (body) => post('/api/users', body)
// Sửa người dùng
export const updateUser = (username, body) => put(`/api/users/${encodeURIComponent(username)}`, body)
// Đặt lại mật khẩu người dùng
export const resetPassword = (username, password) => post(`/api/users/${encodeURIComponent(username)}/password`, { password })
// Xóa người dùng
export const deleteUserApi = (username) => del(`/api/users/${encodeURIComponent(username)}`)
// Đổi quyền riêng của nhiều người dùng
export const setUserPermissionsApi = (usernames, changes) => put('/api/users/permissions', { usernames, changes })
// Bật / tắt một ô trong bảng phân quyền
export const setMatrixCell = (role, permission, on) => put('/api/users/matrix', { role, permission, on })
// Khôi phục bảng phân quyền mặc định
export const resetMatrix = () => del('/api/users/matrix')

// Danh sách cảnh báo theo bộ lọc
export const listAlerts = (filters = {}) => request('/api/alerts' + q(filters))
// Tóm tắt cảnh báo chưa xử lý
export const alertSummary = (network) => request('/api/alerts/summary' + q({ network }))
// Xác nhận cảnh báo
export const ackAlertApi = (id, note) => post(`/api/alerts/${id}/ack`, { note: note || null })
// Giao cảnh báo cho người xử lý
export const assignAlert = (id, assignee) => post(`/api/alerts/${id}/assign`, { assignee: assignee || null })
// Ghi chú cảnh báo
export const noteAlert = (id, note) => post(`/api/alerts/${id}/note`, { note })
// Đóng cảnh báo
export const resolveAlertApi = (id, note) => post(`/api/alerts/${id}/resolve`, { note: note || null })

// Ngưỡng cảnh báo
export const getAlertRules = () => request('/api/alerts/rules')
// Lưu ngưỡng cảnh báo
export const saveAlertRules = (changes) => put('/api/alerts/rules', changes)

// Kênh thông báo
export const getChannels = () => request('/api/alerts/channels')
// Lưu kênh thông báo
export const saveChannels = (channels) => put('/api/alerts/channels', { channels })
// Gửi thử thông báo qua kênh
export const testChannel = (channel) => post('/api/alerts/channels/test', channel)
// Lịch sử gửi thông báo
export const getNotifyLog = (limit = 100) => request('/api/alerts/notify-log' + q({ limit }))

// Danh sách lịch bảo trì
export const listMaintenance = (network, days = 30) => request('/api/alerts/maintenance' + q({ network, days }))
// Tạo lịch bảo trì
export const addMaintenance = (body) => post('/api/alerts/maintenance', body)
// Hủy lịch bảo trì
export const cancelMaintenance = (id) => del(`/api/alerts/maintenance/${id}`)

// Thiết bị có bản sao lưu cấu hình
export const listBackups = (network) => request('/api/backups' + q({ network }))
// Các phiên bản sao lưu của thiết bị
export const backupVersions = (network, device) => request('/api/backups/versions' + q({ network, device }))
// Một bản sao lưu cấu hình
export const getBackup = (id) => request(`/api/backups/${id}`)
// So sánh hai bản sao lưu
export const diffBackups = (a, b) => request('/api/backups/diff' + q({ a, b }))
// Sao lưu cấu hình ngay
export const runBackup = () => post('/api/backups/run')

// Tổng quan IPAM
export const getIpam = (network, fresh = false) => request('/api/ipam' + q({ network, fresh }))
// Thiết bị đầu cuối (IP, MAC, cổng)
export const getEndpoints = (network, fresh = false) => request('/api/ipam/endpoints' + q({ network, fresh }))

// Màn hình chi tiết một thiết bị
export const getDeviceView = (network, device, fresh = false) => request('/api/devices/view' + q({ network, device, fresh }))
// Thiết bị chưa khai báo
export const getUnregistered = (network, fresh = false) => request('/api/devices/unregistered' + q({ network, fresh }))
// Luồng NetFlow gần đây
export const getNetflow = (network, fresh = false, limit = 200) => request('/api/devices/netflow' + q({ network, fresh, limit }))
// Trung bình, cao nhất của từng máy và từng liên kết trong khoảng phút gần nhất
export const getBandwidth = (network, minutes) => request('/api/devices/bandwidth' + q({ network, minutes }))
// Tốc độ gửi / nhận của một máy theo thời gian
export const getHostRates = (network, host, minutes) => request('/api/devices/bandwidth/host' + q({ network, host, minutes }))
// Hàng đợi ưu tiên trên cổng đường lên của switch
export const getQueues = (network) => request('/api/devices/bandwidth/queues' + q({ network }))
// Số flow OpenFlow, byte nhận / gửi cộng dồn, cổng đang lên của từng switch đang chạy
export const getSwitchStats = (network, fresh = false) => request('/api/devices/switch-stats' + q({ network, fresh }))
// Số bản ghi telemetry đã thu của mạng (đo SLA WAN, lưu lượng, sức khỏe) và nguồn nào đang thu
export const getTelemetry = (network) => request('/api/devices/telemetry' + q({ network }))

// Danh sách thiết bị tiếp nhận
export const getOnboarding = (network, fresh = false) => request('/api/onboarding' + q({ network, fresh }))
// Khai báo trước thiết bị (ZTP)
export const planDevice = (body) => post('/api/onboarding/plan', body)
// Hủy khai báo thiết bị
export const removeOnboarding = (network, id) => del(`/api/onboarding/${id}` + q({ network }))
// Duyệt thiết bị mới
export const approveDevice = (network, id, body) => post(`/api/onboarding/${id}/approve` + q({ network }), body)
// Từ chối thiết bị mới
export const rejectDevice = (network, id, note) => post(`/api/onboarding/${id}/reject` + q({ network }), { note })
// Cắm thử thiết bị vào mạng mô phỏng
export const plugDevice = (body) => post('/api/onboarding/simulate', body)
// Rút thiết bị khỏi mạng mô phỏng
export const unplugDevice = (network, id) => post(`/api/onboarding/${id}/unplug` + q({ network }))
// Danh sách chi nhánh
export const getBranches = (network) => request('/api/branches' + q({ network }))
// Xem trước chi nhánh mới
export const previewBranch = (body) => post('/api/branches/preview', body)
// Gửi yêu cầu mở chi nhánh
export const createBranch = (body) => post('/api/branches', body)
// Duyệt mở chi nhánh
export const approveBranch = (network, id) => post(`/api/branches/${id}/approve` + q({ network }))
// Từ chối mở chi nhánh
export const rejectBranch = (network, id, note) => post(`/api/branches/${id}/reject` + q({ network }), { note })
// Hủy yêu cầu mở chi nhánh
export const cancelBranch = (network, id) => del(`/api/branches/${id}` + q({ network }))
// Đóng chi nhánh
export const closeBranch = (network, id, body) => post(`/api/branches/${id}/remove` + q({ network }), body)

// Hẹn giờ áp dụng yêu cầu thay đổi
export const scheduleRequest = (id, at) => post(`/api/approvals/${id}/schedule`, { at })

// Nhập cấu hình intent từ file
export const importConfig = (data, networks, apply) =>
  confirmable((confirmed) => post('/api/system/import', { data, networks, apply, confirmed }))
// Xem trước bản cấu hình mặc định khác cấu hình đang dùng ở đâu
export const getDefaultConfig = () => request('/api/system/default')
// Đưa cấu hình intent về bản mặc định; current: phiên bản lúc xem trước
export const restoreDefaultConfig = (current) => post('/api/system/default/restore', { current })

// Ảnh đại diện cần token nên không gắn thẳng vào <img src>: tải về dạng Blob, null nếu chưa có ảnh
export async function fetchAvatar(username, version) {
  const res = await fetch(`/api/users/${encodeURIComponent(username)}/avatar?v=${version}`, { headers: { Authorization: `Bearer ${getToken()}` } })
  return res.ok ? res.blob() : null
}

// Tải file từ API có kèm token (bản sao lưu .txt / .zip, bản sao CSDL, bản xuất cấu hình)
export async function downloadFile(url, fallbackName) {
  const res = await fetch(url, { headers: { Authorization: `Bearer ${getToken()}` } })
  if (!res.ok) {
    let detail = 'Không tải được file.'
    try {
      detail = (await res.json()).detail || detail
    } catch {
    }
    throw new Error(detail)
  }
  const name = /filename="([^"]+)"/.exec(res.headers.get('content-disposition') || '')?.[1] || fallbackName
  const blobUrl = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = blobUrl
  a.download = name
  a.click()
  URL.revokeObjectURL(blobUrl)
}

export const ALERT_SEVERITY = {
  critical: { label: 'Cao', badge: 'badge-danger' },
  warning: { label: 'Trung bình', badge: 'badge-warning' },
  info: { label: 'Thấp', badge: '' },
}
// Dòng phụ đếm cảnh báo chưa xử lý theo mức: "2 mức cao · 5 trung bình"
export const severityCounts = (s) => `${s.critical ?? 0} mức cao · ${s.warning ?? 0} trung bình`
export const ALERT_STATUS = {
  open: { label: 'Đang mở', badge: 'badge-danger' },
  ack: { label: 'Đã xác nhận', badge: 'badge-warning' },
  resolved: { label: 'Đã xử lý', badge: 'badge-success' },
}
export const BACKUP_CAUSE_BADGE = { first: '', new_run: 'badge-primary', system: 'badge-success', link: 'badge-warning', routing: 'badge-success', unknown: 'badge-danger' }
