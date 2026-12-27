import { getState, newId, setState } from './store'
import { isLocked } from '../auth/permissions'
import {
  createUser,
  deleteUserApi,
  getPermissionMatrix,
  listUsers,
  resetMatrix,
  resetPassword,
  setMatrixCell,
  setUserPermissionsApi,
  updateUser,
} from '../api/nms'

// Thay phần tử cùng id hoặc thêm mới
const upsert = (list, item) =>
  list.some((x) => x.id === item.id) ? list.map((x) => (x.id === item.id ? item : x)) : [...list, item]

// Nạp người dùng và bảng phân quyền từ backend vào kho để các trang đang mở vẽ lại
function applyUsers(data) {
  setState((s) => ({ ...s, users: data.items ?? s.users, rolePermissions: data.matrix ?? s.rolePermissions }))
  return data
}

// Tải lại danh sách người dùng từ backend
export async function syncUsers() {
  return applyUsers(await listUsers())
}

// Chỉ bảng phân quyền (mọi người đăng nhập đọc được) — người không có quyền quản lý người dùng
export async function syncMatrix() {
  const d = await getPermissionMatrix()
  setState((s) => ({ ...s, rolePermissions: d.matrix }))
  return d
}

// Tạo hoặc sửa người dùng rồi tải lại danh sách
export async function saveUser(user) {
  const isNew = !user.id
  if (isNew) {
    await createUser({ username: user.username, password: user.password, fullName: user.fullName, email: user.email, role: user.role, sites: user.sites ?? [], viewSites: user.viewSites ?? [] })
  } else {
    await updateUser(user.username, { fullName: user.fullName, email: user.email, role: user.role, sites: user.sites ?? [], viewSites: user.viewSites ?? [] })
  }
  return syncUsers()
}

// Đổi trạng thái người dùng
export async function setUserStatus(id, status) {
  await updateUser(id, { status })
  return syncUsers()
}

// Xóa người dùng
export async function deleteUser(id) {
  await deleteUserApi(id)
  return syncUsers()
}

// Đặt lại mật khẩu người dùng
export async function setUserPassword(id, password) {
  await resetPassword(id, password)
}

// Tick / bỏ tick một ô của bảng vai trò (backend áp dụng ngay cho mọi thao tác)
export async function setRolePermission(role, permission, on) {
  if (isLocked(role, permission)) return getState()
  applyUsers(await setMatrixCell(role, permission, on))
}

// Khôi phục bảng phân quyền mặc định
export async function resetRolePermissions() {
  applyUsers(await resetMatrix())
}

// Đặt quyền riêng cho một hoặc nhiều tài khoản — backend tính giống hệt cách cũ (ibn/ssot/users.set_permissions)
export async function setUserPermissions(ids, changes) {
  applyUsers(await setUserPermissionsApi(ids, changes))
}

// Mẫu lệnh có biến {{...}} (Hệ thống › Mạng mô phỏng › Lệnh thủ công)
export function saveTemplate(t) {
  const item = { ...t, id: t.id || newId('t') }
  setState((s) => ({ ...s, templates: upsert(s.templates, item) }))
}

// Xóa mẫu câu intent
export function deleteTemplate(id) {
  setState((s) => ({ ...s, templates: s.templates.filter((x) => x.id !== id) }))
}
