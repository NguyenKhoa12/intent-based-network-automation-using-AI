const STORAGE_KEY = 'app_auth'

// Đăng nhập, lưu phiên vào trình duyệt
export async function login(username, password) {
  let res
  try {
    res = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    })
  } catch {
    throw new Error('Không kết nối được tới máy chủ.')
  }

  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Đăng nhập thất bại.')
  }

  localStorage.setItem(STORAGE_KEY, JSON.stringify({ token: data.token, user: data.user }))
  return data.user
}

// Chỉ xóa phiên trên trình duyệt (dùng khi token đã hết hạn)
export function logout() {
  localStorage.removeItem(STORAGE_KEY)
}

// Đăng xuất hẳn: báo backend đóng phiên (ghi vào nhật ký) rồi xóa phiên trên trình duyệt
export async function logoutServer() {
  const token = getToken()
  logout()
  if (token) {
    try {
      await fetch('/api/auth/logout', { method: 'POST', headers: { Authorization: `Bearer ${token}` } })
    } catch {
    }
  }
}

// Đọc phiên đăng nhập đã lưu
function readSession() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

// Token của phiên đăng nhập
export function getToken() {
  return readSession()?.token ?? null
}

// Tài khoản của phiên đăng nhập
export function getStoredUser() {
  return readSession()?.user ?? null
}

// Cập nhật thông tin tài khoản đang đăng nhập (sau /api/auth/me: quyền thực tế, họ tên, email) — giữ nguyên token
export function setStoredUser(user) {
  const s = readSession()
  if (!s) return
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...s, user }))
  } catch {
  }
}
