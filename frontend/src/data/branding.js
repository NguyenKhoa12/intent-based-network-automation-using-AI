import { useEffect, useSyncExternalStore } from 'react'
import { getBranding } from '../api/branding'

let current = { logo: null, cover: null, title: '', text: '' }
let loaded = false
const listeners = new Set()

// Đặt logo, ảnh bìa, dòng giới thiệu mới và báo cho mọi chỗ đang hiện
export function setBranding(next) {
  current = { logo: next?.logo ?? null, cover: next?.cover ?? null, title: next?.title ?? '', text: next?.text ?? '' }
  listeners.forEach((l) => l())
}

// Đọc lại logo, ảnh bìa, dòng giới thiệu từ máy chủ; lỗi thì giữ phần đang hiện
export function refreshBranding() {
  return getBranding().then(setBranding).catch(() => {})
}

// Theo dõi thay đổi giao diện
function subscribe(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

// Giao diện đang dùng {logo, cover: số phiên bản, null khi dùng ảnh mặc định; title, text: dòng giới thiệu trang đăng nhập, '' khi để trống}
export function useBranding() {
  const value = useSyncExternalStore(subscribe, () => current)
  useEffect(() => {
    if (loaded) return
    loaded = true
    refreshBranding()
  }, [])
  return value
}
