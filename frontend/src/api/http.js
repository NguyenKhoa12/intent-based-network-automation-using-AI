import { getToken, logout } from '../auth/authService'

// Gọi API có kèm token đăng nhập.
export async function request(url, options = {}) {
  const token = getToken()
  let res
  try {
    res = await fetch(url, {
      ...options,
      headers: { ...options.headers, ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    })
  } catch {
    throw new Error('Không kết nối được tới máy chủ.')
  }

  if (res.status === 401) {
    logout()
    window.location.assign('/login')
    throw new Error('Phiên đăng nhập đã hết hạn.')
  }

  if (!res.ok) {
    let body = null
    try {
      body = await res.json()
    } catch {
    }
    const detail = body?.detail
    const hint = body?.hint ? `\nGợi ý xử lý (AI): ${body.hint.fix}` : ''
    const err = new Error((typeof detail === 'string' && detail ? detail : 'Yêu cầu thất bại.') + hint)
    err.status = res.status
    err.data = body
    throw err
  }
  return res.json()
}

// Tùy chọn fetch có thân JSON
const withJson = (method, body) => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
})

// Gọi API POST kèm JSON
export const post = (url, body, options) => request(url, { ...withJson('POST', body), ...options })
// Gọi API PUT kèm JSON
export const put = (url, body) => request(url, withJson('PUT', body))
// Gọi API PATCH kèm JSON
export const patch = (url, body) => request(url, withJson('PATCH', body))
// Gọi API DELETE
export const del = (url) => request(url, { method: 'DELETE' })
