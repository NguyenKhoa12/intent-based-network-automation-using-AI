import { chatTime } from './chatText'

// Bản xem trước đã cũ: phải xem trước lại theo mạng hiện tại rồi mới áp dụng được
export default function StaleNote({ m, disabled, onAct }) {
  return (
    <div className="mt">
      <div className="msg msg-warning">
        Bản xem trước này làm lúc {chatTime(m.previewed_at)}, cấu hình hoặc mạng có thể đã đổi từ đó. Xem trước lại rồi mới áp dụng được.
      </div>
      <div className="page-actions mt">
        <button type="button" className="btn btn-sm" disabled={disabled} onClick={() => onAct(m.id, 'recheck')}>Xem trước lại</button>
        <button type="button" className="btn btn-ghost btn-sm" disabled={disabled} onClick={() => onAct(m.id, 'cancel')}>Hủy</button>
      </div>
    </div>
  )
}
