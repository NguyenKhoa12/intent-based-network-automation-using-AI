import EmptyState from '../../components/ui/EmptyState'
import { WAN_LABELS } from '../../utils/sdwan'

// Bảng kèm dòng trống khi không có dữ liệu
export function Table({ columns, children, empty }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead><tr>{columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
        <tbody>
          {children.length ? children : <tr><td colSpan={columns.length}><EmptyState title={empty} /></td></tr>}
        </tbody>
      </table>
    </div>
  )
}

// Đường đang dùng của một chính sách ở một cặp site, kèm SLA đo được; nhóm chia tải hiện từng thành viên
export function PathCell({ path }) {
  if (!path) return <span className="muted">—</span>
  const s = path.sla
  const dot = !s.measured ? '' : !s.up ? 'dot-down' : s.ok ? 'dot-up' : 'dot-warn'
  const members = s.members ? Object.entries(s.members).map(([w, m]) => `${WAN_LABELS[w] ?? w}: ${!m.measured ? 'chưa đo' : m.ok ? 'đạt SLA' : m.why}`) : []
  return (
    <span title={[path.reason, s.measured ? (s.ok ? 'Đạt SLA' : s.why) : 'Chưa có số đo', ...members].filter(Boolean).join('\n')}>
      <span className={'dot ' + dot} />
      <b>{path.wan_label}</b>
      {path.balance && <span className="badge" style={{ marginLeft: 6 }}>chia tải</span>}
      {s.measured && !s.ok && <div className="muted small">{s.why}</div>}
    </span>
  )
}
