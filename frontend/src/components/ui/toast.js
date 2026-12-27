let items = []
const listeners = new Set()

// Báo cho các nơi đang nghe thông báo nổi
function emit() {
  listeners.forEach((l) => l())
}

// Hiện thông báo nổi, tự tắt sau 3,5 giây
export function toast(message, type = 'success') {
  const id = Math.random().toString(36).slice(2)
  items = [...items, { id, message, type }]
  emit()
  setTimeout(() => dismissToast(id), 3500)
}

// Tắt một thông báo nổi
export function dismissToast(id) {
  items = items.filter((t) => t.id !== id)
  emit()
}

// Đăng ký nghe thông báo nổi
export function subscribeToasts(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

// Các thông báo nổi đang hiện
export const getToasts = () => items
