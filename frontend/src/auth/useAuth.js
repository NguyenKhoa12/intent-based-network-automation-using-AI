import { useContext } from 'react'
import { AuthContext } from './AuthContext'

// Ngữ cảnh đăng nhập
export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth phải được dùng bên trong AuthProvider')
  return ctx
}
