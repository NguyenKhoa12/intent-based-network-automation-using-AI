import Icon from '../ui/Icon'
import { fixChoice } from '../../api/intents'

// Các cách sửa đề xuất cho intent không hợp lệ
export default function FixSuggestions({ fixes = [], other = [], network, onUse, disabled }) {
  if (!fixes.length && !other.length) return null
  const use = (f, i) => {
    if (network) fixChoice(network, fixes, i).catch(() => {})
    onUse(f, i)
  }
  return (
    <div className="fix-box" role="group" aria-label="Đề xuất cách sửa">
      <div className="fix-head">
        <Icon name="wrench" size={14} /> Đề xuất cách sửa
        <span className="muted small" style={{ fontWeight: 400 }}>— đã kiểm tra lại; bấm Dùng để phân tích lại câu trước khi lưu</span>
      </div>
      {fixes.map((f, i) => (
        <div key={`${f.edit_id ?? ''}:${f.text}`} className="fix-item">
          <div className="fix-body">
            <div className="fix-title">{f.title}</div>
            <div className="small">
              {f.edit_id ? `Sửa intent #${f.edit_id}: ` : 'Câu: '}
              <b>{f.text}</b>
            </div>
            <div className="small muted">{f.why}</div>
          </div>
          <button type="button" className="btn btn-sm" disabled={disabled} onClick={() => use(f, i)}>Dùng</button>
        </div>
      ))}
      {other.length > 0 && (
        <div className="fix-item small muted" style={{ display: 'block' }}>
          Cách sửa khác (nhập ở trang Tạo intent): {other.map((f) => `"${f.text}"`).join('; ')}
        </div>
      )}
      {fixes[0]?.ranker === 'ml' && <p className="small muted" style={{ margin: '6px 0 0' }}>Thứ tự theo mô hình học từ các lần chọn trước.</p>}
    </div>
  )
}
