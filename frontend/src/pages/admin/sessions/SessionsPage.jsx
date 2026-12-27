import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import Icon from '../../../components/ui/Icon'
import TablePage from '../../../components/ui/TablePage'
import Avatar from '../../../components/ui/Avatar'
import { listSessions } from '../../../api/intents'
import { fmtDuration } from '../../../utils/format'

// Mã phiên rút gọn
const shortSid = (sid) => (sid ? sid.slice(0, 6) : '—')

// Giây -> giờ trên một dòng, ngày ở dòng dưới
function When({ sec }) {
  if (!sec) return <span className="muted">—</span>
  const d = new Date(sec * 1000)
  return (
    <span className="small nowrap">
      {d.toLocaleTimeString('vi-VN')}
      <div className="muted">{d.toLocaleDateString('vi-VN')}</div>
    </span>
  )
}

// Gọi API và tải lại được (reload).
function useLoad(fn) {
  const [state, setState] = useState({ data: null, error: '' })
  const reload = useCallback(
    () => fn().then((data) => setState({ data, error: '' }), (e) => setState((s) => ({ ...s, error: e.message }))),
    [fn],
  )
  useEffect(() => {
    reload()
  }, [reload])
  return [state.data, state.error, reload]
}

// Danh sách phiên đăng nhập: ai, từ đâu, lúc nào, bao lâu
function Sessions({ openAudit }) {
  const [data, error, reload] = useLoad(listSessions)

  const rows = (data?.items ?? []).map((s) => {
    const end = s.ended_at || s.last_seen
    return [
      <div key="u" className="user-chip">
        <Avatar username={s.username} />
        <div>{s.username}<div className="muted small">{s.role}</div></div>
      </div>,
      <span key="sid" className="mono small">{shortSid(s.sid)}</span>,
      <span key="ip" className="mono small">{s.ip}</span>,
      <When key="b" sec={s.started_at} />,
      <When key="l" sec={s.last_seen} />,
      s.ended_at ? (
        <span key="e" className="small">
          <When sec={s.ended_at} />
          {s.end_reason && <div className="muted">{s.end_reason}</div>}
        </span>
      ) : <span key="e" className="badge badge-success">Đang mở</span>,
      <span key="d" className="small nowrap">{end && s.started_at ? fmtDuration((end - s.started_at) * 1000) : '—'}</span>,
      <div key="a" className="row-actions">
        <button type="button" className="btn btn-ghost btn-sm" title="Xem nhật ký của người dùng này trong khoảng thời gian của phiên" onClick={() => openAudit(s, end)}>
          <Icon name="search" size={14} /> Nhật ký
        </button>
      </div>,
    ]
  })

  return (
    <TablePage
      columns={['Người dùng', 'Phiên', 'IP', 'Bắt đầu', 'Hoạt động cuối', 'Kết thúc', 'Thời lượng', '']}
      rows={rows}
      emptyTitle={error || (data ? 'Chưa có phiên nào' : 'Đang tải...')}
      extraActions={<button type="button" className="btn btn-ghost" onClick={reload}><Icon name="refresh" size={16} /> Tải lại</button>}
      note={<p>Mỗi lần đăng nhập là một phiên: tài khoản nào, từ IP nào, bắt đầu và kết thúc lúc nào. Thao tác trong phiên xem ở Nhật ký kiểm toán (nút "Nhật ký" lọc sẵn người dùng và khoảng thời gian của phiên).</p>}
    />
  )
}

// Trang Phiên đăng nhập
export default function SessionsPage() {
  const navigate = useNavigate()
  const openAudit = (s, end) => {
    const q = new URLSearchParams({ user: s.username, from: String(Math.floor(s.started_at)) })
    if (end) q.set('to', String(Math.ceil(end)))
    navigate(`/admin/audit?${q}`)
  }
  return <Sessions openAudit={openAudit} />
}
