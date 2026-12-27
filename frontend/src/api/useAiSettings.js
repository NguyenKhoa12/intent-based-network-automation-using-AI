import { useSyncExternalStore } from 'react'
import { getAiFeatures } from './ai'

let state = null
let loading = false
const listeners = new Set()

// Tải cài đặt chức năng AI
function load() {
  if (loading) return
  loading = true
  getAiFeatures()
    .then((d) => {
      state = Object.fromEntries(d.features.map((f) => [f.code, f.settings]))
    })
    .catch(() => {
      state = state ?? {}
    })
    .finally(() => {
      loading = false
      listeners.forEach((l) => l())
    })
}

// Cập nhật cài đặt AI từ dữ liệu có sẵn hoặc tải lại
export function refreshAiSettings(features) {
  if (features) {
    state = Object.fromEntries(features.map((f) => [f.code, f.settings]))
    listeners.forEach((l) => l())
  } else load()
}

// Đăng ký nghe cài đặt AI
function subscribe(l) {
  listeners.add(l)
  if (state === null) load()
  return () => listeners.delete(l)
}

// Cài đặt chức năng AI: aiOn(mã) cho biết đang bật, aiGet(mã, khóa) đọc một giá trị
export function useAiSettings() {
  const s = useSyncExternalStore(subscribe, () => state)
  return {
    on: (code) => (s?.[code]?.on ?? true) !== false,
    get: (code, key, dflt) => s?.[code]?.[key] ?? dflt,
  }
}
