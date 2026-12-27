import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import TablePage from '../../../components/ui/TablePage'
import Avatar from '../../../components/ui/Avatar'
import Icon from '../../../components/ui/Icon'
import { listAudit } from '../../../api/intents'
import { downloadCsv, fmtTime } from '../../../utils/format'

const SERVER_CATEGORIES = {
  auth: 'Đăng nhập', user: 'Người dùng', config: 'Cấu hình', intent: 'Intent', network: 'Mạng', sdwan: 'SD-WAN',
  assurance: 'Giám sát tuân thủ', alert: 'Cảnh báo', backup: 'Sao lưu cấu hình', system: 'Hệ thống',
}
// Giây -> chuỗi thời gian
const ts = (sec) => fmtTime(sec * 1000)
// Mã phiên rút gọn
const shortSid = (sid) => (sid ? sid.slice(0, 6) : '—')
const PERIODS = [
  ['', 'Mọi lúc'], ['1h', '1 giờ qua'], ['today', 'Hôm nay'], ['24h', '24 giờ qua'], ['7d', '7 ngày qua'], ['30d', '30 ngày qua'], ['custom', 'Khoảng tùy chọn'],
]
const AGO = { '1h': 3600, '24h': 86400, '7d': 7 * 86400, '30d': 30 * 86400 }
// Số có 2 chữ số
const pad = (n) => String(n).padStart(2, '0')
// Giây -> giá trị ô datetime-local
const toInput = (sec) => {
  const d = new Date(sec * 1000)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
// Giá trị ô datetime-local -> giây
const fromInput = (v, end) => (v ? new Date(v).getTime() / 1000 + (end ? 59.999 : 0) : null)

// Khoảng thời gian đang chọn -> { since, until } tính bằng giây
function rangeOf({ period, from, to }) {
  const now = Date.now() / 1000
  if (AGO[period]) return { since: now - AGO[period], until: null }
  if (period === 'today') {
    const d = new Date()
    d.setHours(0, 0, 0, 0)
    return { since: d.getTime() / 1000, until: null }
  }
  if (period === 'custom') return { since: fromInput(from), until: fromInput(to, true) }
  return { since: null, until: null }
}

// Nhật ký thao tác, lọc theo thời gian, người dùng, loại, kết quả, phiên
function AuditLog({ sid, setSid, initial }) {
  const [filters, setFilters] = useState({ category: '', username: initial.user, result: '' })
  const [range, setRange] = useState(initial.range)
  const [items, setItems] = useState(null)
  const [users, setUsers] = useState([])
  const [error, setError] = useState('')
  const [more, setMore] = useState(false)

  const load = useCallback(
    (before) => {
      const { since, until } = rangeOf(range)
      const inRange = (a) => (since == null || a.time >= since) && (until == null || a.time <= until)
      return listAudit({ ...filters, sid, before, since, until, limit: 300 }).then(
        (d) => {
          const got = d.items.filter(inRange)
          setItems((old) => (before ? [...(old ?? []), ...got] : got))
          setUsers(d.users)
          setMore(d.items.length === 300)
          setError('')
        },
        (e) => setError(e.message),
      )
    },
    [filters, sid, range],
  )
  useEffect(() => {
    load()
  }, [load])

  const set = (k) => (e) => setFilters({ ...filters, [k]: e.target.value })
  const rows = (items ?? []).map((a) => [
    <span key="t" className="nowrap small">{ts(a.time)}</span>,
    <div key="u" className="user-chip">
      {a.username && <Avatar username={a.username} />}
      <div>{a.username}{a.role && <div className="muted small">{a.role}</div>}</div>
    </div>,
    <button key="s" type="button" className="btn btn-ghost btn-sm mono" disabled={!a.sid} title="Chỉ xem phiên này" onClick={() => setSid(a.sid)}>{shortSid(a.sid)}</button>,
    <span key="c" className="badge">{SERVER_CATEGORIES[a.category] ?? a.category}</span>,
    a.action,
    <span key="d" className="small" style={{ overflowWrap: 'anywhere' }}>
      {a.detail}
      {a.hint && <div className="ai-box" style={{ marginTop: 4 }}><span className="ai-tag" style={{ marginLeft: 0 }}>BL02</span> {a.hint.cause} — <b>{a.hint.fix}</b></div>}
    </span>,
    a.result === 'ok' ? <span key="r" className="badge badge-success">Thành công</span> : <span key="r" className="badge badge-danger">Lỗi</span>,
    <span key="ip" className="small muted mono">{a.ip ?? ''}</span>,
  ])

  const exportCsv = () =>
    downloadCsv(
      'nhat-ky-kiem-toan.csv',
      ['Thời gian', 'Người dùng', 'Vai trò', 'Phiên', 'IP', 'Nhóm', 'Hành động', 'Chi tiết', 'Kết quả', 'Phiên bản'],
      (items ?? []).map((a) => [ts(a.time), a.username, a.role ?? '', a.sid ?? '', a.ip ?? '', SERVER_CATEGORIES[a.category] ?? a.category, a.action, a.detail, a.result === 'ok' ? 'Thành công' : 'Lỗi', a.revision_id ?? '']),
    )

  return (
    <TablePage
      columns={['Thời gian', 'Người dùng', 'Phiên', 'Nhóm', 'Hành động', 'Chi tiết', 'Kết quả', 'IP']}
      rows={rows}
      filters={
        <>
          <select className="input" aria-label="Lọc thời gian" value={range.period} onChange={(e) => setRange({ ...range, period: e.target.value })}>
            {PERIODS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          {range.period === 'custom' && (
            <>
              <input className="input" type="datetime-local" aria-label="Từ lúc" title="Từ lúc" value={range.from} onChange={(e) => setRange({ ...range, from: e.target.value })} />
              <input className="input" type="datetime-local" aria-label="Đến lúc" title="Đến lúc" value={range.to} onChange={(e) => setRange({ ...range, to: e.target.value })} />
            </>
          )}
          <select className="input" aria-label="Lọc nhóm" value={filters.category} onChange={set('category')}>
            <option value="">Mọi nhóm</option>
            {Object.entries(SERVER_CATEGORIES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <select className="input" aria-label="Lọc người dùng" value={filters.username} onChange={set('username')}>
            <option value="">Mọi người dùng</option>
            {users.map((u) => <option key={u}>{u}</option>)}
          </select>
          <select className="input" aria-label="Lọc kết quả" value={filters.result} onChange={set('result')}>
            <option value="">Mọi kết quả</option>
            <option value="ok">Thành công</option>
            <option value="error">Lỗi</option>
          </select>
          {sid && (
            <button type="button" className="chip on" onClick={() => setSid('')} title="Bỏ lọc phiên">
              Phiên {shortSid(sid)} ×
            </button>
          )}
        </>
      }
      extraActions={
        <>
          <button type="button" className="btn btn-ghost" onClick={() => load()}><Icon name="refresh" size={16} /> Tải lại</button>
          <button type="button" className="btn btn-ghost" disabled={!items?.length} onClick={exportCsv}><Icon name="download" size={16} /> Xuất CSV</button>
        </>
      }
      emptyTitle={error || (items ? 'Chưa có nhật ký' : 'Đang tải...')}
      note={
        <>
          <p>Nhật ký lưu trên máy chủ: ai (tài khoản, vai trò, IP), lúc nào, trong phiên đăng nhập nào, làm gì và kết quả.</p>
          {more && (
            <p>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => load(items[items.length - 1].id)}>Tải thêm dòng cũ hơn</button>
            </p>
          )}
        </>
      }
    />
  )
}

// Trang Nhật ký thao tác
export default function AuditPage() {
  const [params, setParams] = useSearchParams()
  const sid = params.get('sid') || ''
  const from = Number(params.get('from')) || 0
  const to = Number(params.get('to')) || 0
  const initial = {
    user: params.get('user') || '',
    range: from || to ? { period: 'custom', from: from ? toInput(from) : '', to: to ? toInput(to) : '' } : { period: '', from: '', to: '' },
  }
  const key = `${initial.user}|${from}|${to}`
  return <AuditLog key={key} sid={sid} initial={initial} setSid={(x) => setParams(x ? { sid: x } : {})} />
}
