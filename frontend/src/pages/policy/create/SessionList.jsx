import { useState } from 'react'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Icon from '../../../components/ui/Icon'
import { newChat, openChat, remove, rename } from '../../../data/chats'
import { chatTime } from './chatText'

const DAY = 86400000
// Nhóm phiên theo ngày dùng gần nhất
function groupOf(seconds) {
  const midnight = new Date().setHours(0, 0, 0, 0)
  const t = seconds * 1000
  if (t >= midnight) return 'Hôm nay'
  if (t >= midnight - DAY) return 'Hôm qua'
  return t >= midnight - 7 * DAY ? '7 ngày qua' : 'Cũ hơn'
}

// Ô đổi tên phiên: Enter hoặc rời ô để lưu, Esc để bỏ
function RenameField({ session, onDone }) {
  const [title, setTitle] = useState(session.title)
  const save = () => {
    if (title.trim() && title.trim() !== session.title) rename(session.id, title.trim())
    onDone()
  }
  return (
    <input className="input chat-rename" aria-label="Tên phiên" value={title} maxLength={80} autoFocus onFocus={(e) => e.target.select()}
      onChange={(e) => setTitle(e.target.value)} onBlur={save}
      onKeyDown={(e) => {
        if (e.key === 'Enter') e.currentTarget.blur()
        if (e.key === 'Escape') onDone()
      }} />
  )
}

// Cột trái: nút mở phiên mới và các phiên đã lưu của tài khoản
export default function SessionList({ sessions, open, error, canWrite, collapsed, onToggle, onPicked }) {
  const [renaming, setRenaming] = useState(null)
  const [removing, setRemoving] = useState(null)
  const groups = []
  for (const s of sessions ?? []) {
    const g = groupOf(s.updated_at)
    if (groups.at(-1)?.name !== g) groups.push({ name: g, items: [] })
    groups.at(-1).items.push(s)
  }
  const start = () => { newChat(); onPicked() }
  if (collapsed) {
    return (
      <nav className="chat-side chat-rail" aria-label="Các phiên trò chuyện">
        <button type="button" className="icon-btn" aria-label="Mở danh sách phiên" title="Mở danh sách phiên" aria-expanded={false} onClick={onToggle}><Icon name="chevronsRight" size={18} /></button>
        <button type="button" className="icon-btn" aria-label="Phiên trò chuyện mới" title="Phiên trò chuyện mới" disabled={!canWrite} onClick={start}><Icon name="plus" size={18} /></button>
      </nav>
    )
  }
  return (
    <nav className="chat-side" aria-label="Các phiên trò chuyện">
      <div className="chat-side-top">
        <button type="button" className="btn chat-new" disabled={!canWrite} onClick={start}><Icon name="plus" size={16} /> Phiên trò chuyện mới</button>
        <button type="button" className="icon-btn chat-fold" aria-label="Thu nhỏ danh sách phiên" title="Thu nhỏ danh sách phiên" aria-expanded onClick={onToggle}><Icon name="chevronsLeft" size={18} /></button>
      </div>
      <div className="chat-side-list">
        {!sessions && <p className="small muted chat-side-note">{error || 'Đang tải...'}</p>}
        {sessions?.length === 0 && <p className="small muted chat-side-note">Chưa có phiên nào.{canWrite && ' Gửi câu đầu tiên là phiên được lưu ở đây.'}</p>}
        {groups.map((g) => (
          <section key={g.name}>
            <h3 className="chat-side-group">{g.name}</h3>
            {g.items.map((s) => (renaming === s.id ? <RenameField key={s.id} session={s} onDone={() => setRenaming(null)} /> : (
              <div key={s.id} className={'chat-side-item' + (s.id === open ? ' active' : '')}>
                <button type="button" className="chat-side-open" aria-current={s.id === open ? 'true' : undefined} title={s.title}
                  onClick={() => { openChat(s.id); onPicked() }}>
                  <span className="chat-side-title">{s.title}</span>
                  <span className="chat-side-time">{s.busy ? 'Đang xử lý...' : `Bắt đầu ${chatTime(s.started_at)}`}</span>
                </button>
                <span className="chat-side-tools">
                  <button type="button" className="icon-btn" aria-label={`Đổi tên phiên ${s.title}`} title="Đổi tên" onClick={() => setRenaming(s.id)}><Icon name="edit" size={14} /></button>
                  <button type="button" className="icon-btn danger" aria-label={`Xóa phiên ${s.title}`} title="Xóa phiên" disabled={!!s.busy} onClick={() => setRemoving(s)}><Icon name="trash" size={14} /></button>
                </span>
              </div>
            )))}
          </section>
        ))}
      </div>
      {removing && (
        <ConfirmModal title="Xóa phiên trò chuyện" confirmLabel="Xóa phiên" onClose={() => setRemoving(null)} onConfirm={() => remove(removing.id)}
          message={`Xóa hẳn phiên "${removing.title}" và mọi tin nhắn trong đó? Intent đã tạo từ phiên này vẫn giữ nguyên trên mạng.`} />
      )}
    </nav>
  )
}
