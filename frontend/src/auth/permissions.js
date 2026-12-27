import { getState } from '../data/store'

export const DEFAULT_PERMISSIONS = {
  'network.control': ['super_admin', 'network_admin', 'operator'],
  'config.write': ['super_admin', 'network_admin'],
  'config.approve': ['super_admin', 'network_admin'],
  'alert.handle': ['super_admin', 'network_admin', 'operator'],
  'users.manage': ['super_admin'],
  'logs.clear': ['super_admin'],
  'settings.system': ['super_admin', 'network_admin'],
}

export const PERMISSION_LABELS = {
  'network.control': 'Chạy lệnh kiểm tra, bật/tắt liên kết, đo sức khỏe và SLA, sao lưu cấu hình ngay',
  'config.write': 'Tạo/sửa intent, VLAN, SD-WAN, controller, mẫu cấu hình',
  'config.approve': 'Duyệt yêu cầu thay đổi intent trước khi triển khai, hẹn giờ triển khai',
  'alert.handle': 'Xác nhận, giao người xử lý và đóng cảnh báo',
  'users.manage': 'Quản lý người dùng và phân quyền',
  'logs.clear': 'Xóa log',
  'settings.system': 'Đổi cài đặt hệ thống (AI, thông báo, lịch bảo trì, sao lưu hệ thống)',
}
export const PERMISSION_KEYS = Object.keys(PERMISSION_LABELS)

// Super admin luôn giữ quyền quản lý người dùng: bỏ tick ô này thì không còn ai mở lại được trang phân quyền.
export function isLocked(role, permission) {
  return role === 'super_admin' && permission === 'users.manage'
}

// Bảng vai trò đang dùng: bảng đã chỉnh trên web (nếu có), không thì bảng mặc định
function roleMatrix(state = getState()) {
  return state.rolePermissions ?? DEFAULT_PERMISSIONS
}

// Quyền của một vai trò (theo bảng đang dùng)
export function can(role, permission, state) {
  if (isLocked(role, permission)) return true
  return (roleMatrix(state)[permission] ?? DEFAULT_PERMISSIONS[permission])?.includes(role) ?? false
}

// Các quyền vai trò có, dạng mảng khóa quyền
export function rolePermissions(role, state) {
  return PERMISSION_KEYS.filter((k) => can(role, k, state))
}

// Quyền thực tế của một tài khoản: quyền riêng nếu đã đặt, không thì theo vai trò.
export function effectivePermissions(user, state = getState()) {
  if (!user) return []
  if (Array.isArray(user.effective)) return user.effective
  const record = state.users.find((u) => u.username.toLowerCase() === user.username?.toLowerCase())
  if (Array.isArray(record?.effective)) return record.effective
  if (Array.isArray(user.permissions) && 'custom' in user) return user.permissions
  const custom = record?.permissions ?? user.permissions
  const role = record?.role ?? user.role
  if (!custom) return rolePermissions(role, state)
  return PERMISSION_KEYS.filter((k) => isLocked(role, k) || custom.includes(k))
}

// Tài khoản có quyền này không
export function canUser(user, permission, state) {
  return effectivePermissions(user, state).includes(permission)
}
