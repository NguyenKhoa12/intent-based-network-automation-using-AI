import { canUser } from './permissions'
import { useAuth } from './useAuth'
import { useStore } from '../data/store'

// Tài khoản đang đăng nhập có quyền này không
export function useCan(permission) {
  const { user } = useAuth()
  const users = useStore((s) => s.users)
  const rolePermissions = useStore((s) => s.rolePermissions)
  if (Array.isArray(user?.permissions)) return user.permissions.includes(permission)
  return canUser(user, permission, { users, rolePermissions })
}
