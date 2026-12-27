export const ROLES = [
  { value: 'super_admin', label: 'Super Admin', badge: 'badge-primary' },
  { value: 'network_admin', label: 'Network Admin', badge: 'badge-success' },
  { value: 'operator', label: 'Operator', badge: 'badge-warning' },
  { value: 'viewer', label: 'Viewer', badge: '' },
]

// Thông tin vai trò theo mã
export function getRole(value) {
  return ROLES.find((r) => r.value === value)
}

// Nhãn vai trò theo mã
export function getRoleLabel(value) {
  return getRole(value)?.label ?? value
}
