const MAX = 1000

// Lời báo yêu cầu chạm tới nơi ngoài phạm vi chi nhánh: vẫn gửi được nhưng phải chờ duyệt
export function OutsideNote({ text }) {
  if (!text) return null
  return <div className="msg msg-warning mt">{text}</div>
}

// Ô trình bày lý do gửi kèm yêu cầu, người duyệt đọc ở trang Yêu cầu thay đổi
export default function ReasonBox({ id, value, onChange, disabled }) {
  return (
    <div className="field mt reason-box">
      <label htmlFor={`reason-${id}`}>Lý do gửi người duyệt (không bắt buộc)</label>
      <textarea id={`reason-${id}`} className="input" rows={2} maxLength={MAX} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}
        placeholder="Vì sao cần thay đổi này, dùng cho việc gì, trong bao lâu" />
    </div>
  )
}
