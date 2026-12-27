import { useSyncExternalStore } from 'react'

const STORAGE_KEY = 'app_theme'
const EVENT = 'app-themechange'
// Trình duyệt đang ở chế độ tối không
const systemDark = () => window.matchMedia?.('(prefers-color-scheme: dark)')

// Chủ đề đã lưu
export function getStoredTheme() {
  try {
    const v = localStorage.getItem(STORAGE_KEY)
    return v === 'dark' || v === 'system' ? v : 'light'
  } catch {
    return 'light'
  }
}

// Giao diện thực tế của một lựa chọn
export function resolveTheme(pref) {
  return pref === 'system' ? (systemDark()?.matches ? 'dark' : 'light') : pref
}

// Áp chủ đề lên trang
export function applyTheme(pref) {
  document.documentElement.setAttribute('data-theme', resolveTheme(pref))
}

// Đổi và lưu chủ đề
export function setTheme(pref) {
  try {
    localStorage.setItem(STORAGE_KEY, pref)
  } catch {
  }
  applyTheme(pref)
  window.dispatchEvent(new Event(EVENT))
}

// Nút sáng/tối trên thanh trên cùng: đổi sang giao diện ngược với giao diện đang hiển thị
export function toggleTheme() {
  setTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark')
}

// Gọi một lần lúc khởi động: đang chọn "theo hệ thống" thì đổi theo khi hệ điều hành chuyển sáng/tối
export function watchSystemTheme() {
  const m = systemDark()
  m?.addEventListener?.('change', () => {
    if (getStoredTheme() !== 'system') return
    applyTheme('system')
    window.dispatchEvent(new Event(EVENT))
  })
}

// Đăng ký nghe đổi chủ đề
const subscribe = (cb) => {
  window.addEventListener(EVENT, cb)
  return () => window.removeEventListener(EVENT, cb)
}

// Giao diện đang hiển thị ('light' | 'dark'): dùng trong component cần vẽ lại khi đổi (sơ đồ mạng, nút sáng/tối)
export function useTheme() {
  return useSyncExternalStore(subscribe, () => document.documentElement.getAttribute('data-theme') || 'light')
}

// Lựa chọn đang lưu ('light' | 'dark' | 'system'): dùng ở trang Tài khoản › Giao diện
export function useThemePref() {
  return useSyncExternalStore(subscribe, getStoredTheme)
}
