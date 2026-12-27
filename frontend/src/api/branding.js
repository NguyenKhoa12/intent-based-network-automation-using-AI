import { del, put, request } from './http'

// Logo, ảnh bìa và dòng giới thiệu đang dùng {logo, cover, title, text}; không cần đăng nhập vì trang đăng nhập cũng gọi
export async function getBranding() {
  const res = await fetch('/api/branding')
  if (!res.ok) throw new Error('Không đọc được logo và ảnh bìa.')
  return res.json()
}

// Đổi logo hoặc ảnh bìa: gửi thẳng file ảnh trong thân yêu cầu (chỉ Super Admin)
export const uploadBranding = (kind, blob) =>
  request(`/api/branding/${kind}`, { method: 'PUT', headers: { 'Content-Type': blob.type || 'application/octet-stream' }, body: blob })

// Lưu dòng giới thiệu trang đăng nhập, để trống thì không hiện (chỉ Super Admin)
export const saveBrandingText = (title, text) => put('/api/branding/text', { title, text })

// Dùng lại logo hoặc ảnh bìa mặc định (chỉ Super Admin)
export const resetBranding = (kind) => del(`/api/branding/${kind}`)

// Địa chỉ file ảnh của một phiên bản logo / ảnh bìa
export const brandingUrl = (kind, version) => `/api/branding/${kind}?v=${version}`
