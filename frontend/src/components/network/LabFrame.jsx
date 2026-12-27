import EmptyState from '../ui/EmptyState'
import { LabLink } from './NetworkGate'

// Khung trang xem phần chạy kèm mạng doanh nghiệp: mạng chưa chạy thì dẫn về Mạng mô phỏng, đang tải, lỗi đọc dữ liệu
export default function LabFrame({ v, state, reload, what, children }) {
  if (!v.liveData) {
    return (
      <div className="page">
        <div className="card">
          <EmptyState title="Mạng chưa chạy" hint={`${what} chỉ có dữ liệu khi mạng doanh nghiệp đang chạy (netlab-agent đang dựng mạng hoặc dựng lỗi — xem Hệ thống › Mạng mô phỏng).`}>
            {v.manage ? <LabLink netParam={v.netParam} /> : null}
          </EmptyState>
        </div>
      </div>
    )
  }
  if (!state.data) {
    return (
      <div className="page">
        <div className="card">
          {state.error ? (
            <EmptyState title={`Không đọc được ${what.toLowerCase()}`} hint={state.error}>
              <button type="button" className="btn btn-sm" onClick={reload}>Thử lại</button>
            </EmptyState>
          ) : (
            <EmptyState title="Đang tải..." />
          )}
        </div>
      </div>
    )
  }
  return (
    <div className="page">
      {state.error && <p className="small" style={{ color: 'var(--danger)' }}>Lần đọc gần nhất lỗi: {state.error} (đang hiện dữ liệu cũ)</p>}
      {children}
    </div>
  )
}

// Các lỗi cấu hình agent báo khi dựng phần này (thiếu chương trình, cấu hình sai...)
export function ErrorList({ errors }) {
  if (!errors?.length) return null
  return (
    <div className="msg msg-warning" role="alert" style={{ marginBottom: 16 }}>
      {errors.slice(0, 6).map((e) => <div key={e}>{e}</div>)}
      {errors.length > 6 && <div className="small muted">… và {errors.length - 6} lỗi khác</div>}
    </div>
  )
}

// Hàng ô số liệu tổng quan
export function StatGrid({ stats }) {
  return (
    <div className="stat-grid">
      {stats.map(([label, value, hint]) => (
        <div className="card stat-card" key={label}>
          <div>
            <div className="stat-label">{label}</div>
            <div className="stat-value">{value}</div>
            {hint && <div className="small muted">{hint}</div>}
          </div>
        </div>
      ))}
    </div>
  )
}

// Huy hiệu trạng thái: tốt (xanh), cảnh báo (vàng), hỏng (đỏ)
export function StateBadge({ ok, warn, children }) {
  const cls = ok ? 'badge-success' : warn ? 'badge-warning' : 'badge-danger'
  return <span className={'badge ' + cls}>{children}</span>
}
