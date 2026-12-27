import { useSyncExternalStore } from 'react'
import { dismissToast, getToasts, subscribeToasts } from './toast'

// Vùng hiện thông báo nổi
export default function Toaster() {
  const items = useSyncExternalStore(subscribeToasts, getToasts)
  return (
    <div className="toaster" role="status" aria-live="polite">
      {items.map((t) => (
        <div key={t.id} className={'toast toast-' + t.type}>
          <span>{t.message}</span>
          <button type="button" aria-label="Đóng" onClick={() => dismissToast(t.id)}>×</button>
        </div>
      ))}
    </div>
  )
}
