import Icon from './Icon'

// Khối hiển thị khi chưa có dữ liệu
export default function EmptyState({ title = 'Chưa có dữ liệu', hint, children }) {
  return (
    <div className="empty">
      <div className="empty-icon"><Icon name="inbox" size={22} /></div>
      <div className="empty-title">{title}</div>
      {hint && <div className="empty-hint">{hint}</div>}
      {children && <div className="empty-actions">{children}</div>}
    </div>
  )
}
