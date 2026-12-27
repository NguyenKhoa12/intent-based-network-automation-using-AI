const FIELDS = { text: 'câu intent', params: 'tham số', enabled: 'bật/tắt' }

// Một intent trên một dòng: số, tóm tắt, câu gốc
export function IntentLine({ intent: i }) {
  return (
    <span><b>#{i.id}</b> {i.summary} <span className="muted">— “{i.text}”{!i.enabled && ' (đang tắt)'}</span></span>
  )
}

// Danh sách intent thêm, bỏ, đổi giữa hai phiên bản cấu hình
export default function RevisionDiff({ diff, empty = 'Không có thay đổi.' }) {
  if (!diff.added.length && !diff.removed.length && !diff.changed.length) return <p className="muted small">{empty}</p>
  return (
    <>
      {diff.added.map((i) => <div key={`a${i.id}`} className="msg msg-success">Thêm <IntentLine intent={i} /></div>)}
      {diff.removed.map((i) => <div key={`r${i.id}`} className="msg msg-error">Bỏ <IntentLine intent={i} /></div>)}
      {diff.changed.map((c) => (
        <div key={`c${c.after.id}`} className="msg msg-warning">
          Đổi <b>#{c.after.id}</b> ({c.fields.map((f) => FIELDS[f]).join(', ')}):
          <div className="small">Trước: {c.before.summary}{!c.before.enabled && ' (tắt)'}</div>
          <div className="small">Sau: {c.after.summary}{!c.after.enabled && ' (tắt)'}</div>
        </div>
      ))}
    </>
  )
}
