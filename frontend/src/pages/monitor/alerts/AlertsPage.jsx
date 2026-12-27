import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import TablePage from '../../../components/ui/TablePage'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import Avatar from '../../../components/ui/Avatar'
import { toast } from '../../../components/ui/toast'
import { useAuth } from '../../../auth/useAuth'
import { useCan } from '../../../auth/useCan'
import { useScope } from '../../../data/scope'
import { ackAlertApi, ALERT_SEVERITY, ALERT_STATUS, assignAlert, listAlerts, noteAlert, resolveAlertApi, severityCounts, userDirectory } from '../../../api/nms'
import { downloadCsv, fmtAgo, fmtDuration, fmtTime } from '../../../utils/format'

// Giây -> chuỗi thời gian
const ts = (sec) => fmtTime(sec * 1000)
const RANGES = [[24, '24 giờ'], [168, '7 ngày'], [720, '30 ngày']]
// Chuỗi trạng thái cảnh báo kèm người xử lý
const statusText = (a) => (a.status === 'resolved' ? (a.resolved_by ? `Đã xử lý (${a.resolved_by})` : 'Tự hồi phục') : a.status_label)

// Xuất lịch sử cảnh báo ra file CSV
function exportAlerts(items) {
  downloadCsv(
    'lich-su-canh-bao.csv',
    ['#', 'Mức độ', 'Loại', 'Nguồn', 'Mạng', 'Chi nhánh', 'Thiết bị', 'Nội dung', 'Xảy ra lúc', 'Xác nhận lúc', 'Xác nhận bởi',
      'Giao cho', 'Hết lúc', 'Gián đoạn (giây)', 'Trạng thái', 'Trong giờ bảo trì'],
    items.map((a) => [a.id, ALERT_SEVERITY[a.severity]?.label, a.kind_label, a.source, a.network_label ?? '', a.site_label ?? a.site ?? '',
      a.device ?? a.link ?? '',
      a.message, ts(a.time), a.ack_at ? ts(a.ack_at) : '', a.ack_by ?? '', a.assignee ?? '', a.resolved_at ? ts(a.resolved_at) : '',
      a.duration_s ?? '', statusText(a), a.suppressed ? 'Có' : '']),
  )
}

// Hộp chi tiết cảnh báo: xác nhận, giao, ghi chú, đóng
function AlertModal({ alert: a0, users, canHandle, onChanged, onClose }) {
  const [a, setA] = useState(a0)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const run = async (fn, msg) => {
    setBusy(true)
    try {
      const r = await fn()
      setA(r)
      onChanged()
      if (msg) toast(msg)
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }
  const sev = ALERT_SEVERITY[a.severity] ?? ALERT_SEVERITY.warning
  return (
    <Modal title={`Cảnh báo #${a.id}`} onClose={onClose} wide>
      <div className="modal-body">
        <p style={{ marginTop: 0 }}>
          <span className={'badge ' + sev.badge}>{sev.label}</span> <span className="badge">{a.kind_label}</span>{' '}
          <span className={'badge ' + ALERT_STATUS[a.status].badge}>{statusText(a)}</span>
          {a.suppressed && <span className="badge badge-warning" title="Xảy ra trong giờ bảo trì: không gửi thông báo">Bảo trì</span>}
        </p>
        <p style={{ fontWeight: 600 }}>{a.message}</p>
        <dl className="kv small">
          <dt>Mạng</dt><dd>{a.network_label ?? a.network ?? '—'}</dd>
          <dt>Chi nhánh</dt><dd>{a.site_label ?? a.site ?? 'Cả mạng (không gắn chi nhánh)'}</dd>
          <dt>Nguồn</dt><dd className="mono">{a.source}</dd>
          {(a.device || a.link) && <><dt>Thiết bị</dt><dd className="mono">{a.device ?? a.link}</dd></>}
          <dt>Xảy ra lúc</dt><dd>{ts(a.time)} ({fmtAgo(a.time * 1000)})</dd>
          {a.ack_at && <><dt>Xác nhận</dt><dd>{a.ack_by && <Avatar username={a.ack_by} size="xs" />} {a.ack_by} lúc {ts(a.ack_at)} (sau {fmtDuration((a.ack_at - a.time) * 1000)})</dd></>}
          {a.resolved_at && <><dt>Hết lúc</dt><dd>{ts(a.resolved_at)} — gián đoạn {fmtDuration((a.resolved_at - a.time) * 1000)}</dd></>}
          {a.notified > 0 && <><dt>Đã báo</dt><dd>{a.notified} lần qua kênh thông báo</dd></>}
        </dl>
        <div className="field">
          <label htmlFor="al-assign">Người xử lý</label>
          <div className="user-chip">
            {a.assignee && <Avatar username={a.assignee} />}
            <select id="al-assign" className="input" value={a.assignee ?? ''} disabled={!canHandle || busy}
              onChange={(e) => run(() => assignAlert(a.id, e.target.value), e.target.value ? `Đã giao cho ${e.target.value}` : 'Đã bỏ giao')}>
              <option value="">(chưa giao)</option>
              {users.map((u) => <option key={u.username} value={u.username}>{u.fullName} ({u.username})</option>)}
            </select>
          </div>
          <span className="field-hint">Người được giao nhận email nếu có kênh email bật "gửi cho người được giao" (Hệ thống › Cảnh báo & thông báo)</span>
        </div>
        <h3 className="small" style={{ margin: '12px 0 6px' }}>Ghi chú xử lý</h3>
        {a.notes?.length ? (
          <ul className="feed">
            {a.notes.map((n, k) => (
              <li key={k}><span className="feed-time wide">{ts(n.time)}</span><div className="feed-body">{n.user && <Avatar username={n.user} size="xs" />} <b>{n.user}</b>: {n.text}</div></li>
            ))}
          </ul>
        ) : <p className="muted small">Chưa có ghi chú.</p>}
        {canHandle && (
          <div className="inline-fields" style={{ marginTop: 8 }}>
            <input className="input" style={{ flex: 1 }} aria-label="Ghi chú" placeholder="Đã làm gì, nguyên nhân..." value={note} onChange={(e) => setNote(e.target.value)} />
            <button type="button" className="btn btn-ghost" disabled={busy || !note.trim()} onClick={() => run(() => noteAlert(a.id, note), 'Đã ghi chú').then(() => setNote(''))}>Ghi chú</button>
          </div>
        )}
      </div>
      <div className="modal-foot">
        {canHandle && a.status === 'open' && (
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => run(() => ackAlertApi(a.id), 'Đã xác nhận')}>Xác nhận</button>
        )}
        {canHandle && a.status !== 'resolved' && (
          <button type="button" className="btn" disabled={busy} onClick={() => run(() => resolveAlertApi(a.id, note), 'Đã đóng cảnh báo')}>Đóng (đã xử lý)</button>
        )}
        <button type="button" className="btn btn-ghost" onClick={onClose}>Đóng cửa sổ</button>
      </div>
    </Modal>
  )
}

// Trang Cảnh báo
export default function AlertsPage() {
  const { user } = useAuth()
  const scope = useScope()
  const site = scope.code
  const canHandle = useCan('alert.handle')
  const [f, setF] = useState({ status: 'active', severity: '', mine: false, hours: 168 })
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [users, setUsers] = useState([])
  const location = useLocation()
  const navigate = useNavigate()
  const [viewing, setViewing] = useState(() => location.state?.alert ?? null)

  const load = useCallback(() => {
    listAlerts({ status: f.status === 'all' ? '' : f.status, severity: f.severity, assignee: f.mine ? user.username : '', hours: f.hours, site })
      .then((d) => { setData(d); setError('') }, (e) => setError(e.message))
  }, [f, user.username, site])
  useEffect(() => {
    load()
    const t = setInterval(load, 15000)
    return () => clearInterval(t)
  }, [load])
  useEffect(() => {
    if (location.state?.alert) navigate(location.pathname + location.search, { replace: true, state: null })
  }, [location, navigate])
  useEffect(() => {
    userDirectory().then((d) => setUsers(d.items)).catch(() => {})
  }, [])

  const items = data?.items ?? []
  const st = data?.stats
  const sm = data?.summary
  const rows = items.map((a) => {
    const sev = ALERT_SEVERITY[a.severity] ?? ALERT_SEVERITY.warning
    return [
      <span key="id" className="mono small nowrap">#{a.id}</span>,
      <span key="sv" className={'badge nowrap ' + sev.badge}>{sev.label}</span>,
      <div key="m" style={{ minWidth: 260 }}>
        <div style={{ fontWeight: a.status === 'resolved' ? 400 : 500 }}>{a.message}</div>
        <div className="muted small">
          {a.kind_label}{a.notes?.length ? ` · ${a.notes.length} ghi chú` : ''}
          {a.suppressed && <span className="badge badge-warning" style={{ marginLeft: 6 }} title="Xảy ra trong giờ bảo trì">Bảo trì</span>}
        </div>
      </div>,
      <span key="si" className="small nowrap" title={a.site_label ?? undefined}>{a.site ?? <span className="muted">Cả mạng</span>}</span>,
      <span key="t" className="nowrap small" title={fmtAgo(a.time * 1000)}>{ts(a.time)}</span>,
      <span key="st" className="nowrap">
        <span className={'badge ' + ALERT_STATUS[a.status].badge}>{statusText(a)}</span>
        {(a.assignee || a.ack_by) && a.status !== 'resolved' && (
          <div className="muted small"><Avatar username={a.assignee || a.ack_by} size="xs" /> {a.assignee || a.ack_by}</div>
        )}
      </span>,
      <button key="a" type="button" className="btn btn-ghost btn-sm nowrap" aria-label={`Xem chi tiết cảnh báo ${a.id}`} onClick={() => setViewing(a)}>
        <Icon name="logs" size={14} /> Xem chi tiết
      </button>,
    ]
  })
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })

  return (
    <>
      <TablePage
        top={
          <>
            {sm?.maintenance && (
              <div className="msg msg-warning" style={{ marginBottom: 12 }}>
                Đang trong lịch bảo trì: {sm.maintenance.reason} (tới {ts(sm.maintenance.end)}) — cảnh báo vẫn ghi nhưng không gửi thông báo
                {sm.maintenance.pause_fix ? ', vòng Assurance tạm dừng tự khắc phục' : ''}. <Link to="/changes/maintenance">Xem lịch</Link>
              </div>
            )}
            <div className="stat-grid">
              {[
                ['Chưa xử lý', sm?.open ?? '—', sm ? severityCounts(sm) : ''],
                ['Chưa ai xác nhận', sm?.unacked ?? '—', 'Kênh thông báo nhắc lại nếu có đặt'],
                ['MTTA', st?.mtta_s != null ? fmtDuration(st.mtta_s * 1000) : '—', 'Trung bình tới khi có người xác nhận'],
                ['MTTR', st?.mttr_s != null ? fmtDuration(st.mttr_s * 1000) : '—', 'Trung bình tới khi sự cố hết'],
              ].map(([label, value, hint]) => (
                <div className="card stat-card" key={label}>
                  <div>
                    <div className="stat-label">{label}</div>
                    <div className="stat-value">{value}</div>
                    {hint && <div className="muted small">{hint}</div>}
                  </div>
                </div>
              ))}
            </div>
          </>
        }
        columns={['Mã', 'Mức độ', 'Nội dung', 'Chi nhánh', 'Thời gian', 'Trạng thái', '']}
        rows={rows}
        filters={
          <>
            <select className="input" aria-label="Lọc trạng thái" value={f.status} onChange={set('status')}>
              <option value="active">Chưa xử lý</option>
              <option value="open">Đang mở (chưa xác nhận)</option>
              <option value="ack">Đã xác nhận</option>
              <option value="resolved">Đã xử lý</option>
              <option value="all">Tất cả</option>
            </select>
            <select className="input" aria-label="Lọc mức độ" value={f.severity} onChange={set('severity')}>
              <option value="">Mọi mức độ</option>
              {Object.entries(ALERT_SEVERITY).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
            </select>
            <select className="input" aria-label="Khoảng thời gian" value={f.hours} onChange={(e) => setF({ ...f, hours: Number(e.target.value) })}>
              {RANGES.map(([h, l]) => <option key={h} value={h}>{l}</option>)}
            </select>
            <label className="check"><input type="checkbox" checked={f.mine} onChange={set('mine')} /> Giao cho tôi</label>
          </>
        }
        extraActions={
          <>
            <button type="button" className="btn btn-ghost" onClick={load}><Icon name="refresh" size={16} /> Tải lại</button>
            <button type="button" className="btn btn-ghost" disabled={!items.length} onClick={() => exportAlerts(items)}><Icon name="download" size={16} /> Xuất CSV</button>
          </>
        }
        emptyTitle={error || (data ? 'Không có cảnh báo' : 'Đang tải...')}
        emptyHint="Backend giám sát liên tục (kể cả khi không ai mở website): liên kết / thiết bị mất, ngưỡng cảnh báo, lệch cấu hình, kiểm chứng, SD-WAN, sức khỏe mạng, cấu hình thiết bị đổi, xung đột IP, thiết bị lạ."
        note={
          <p>
            Cảnh báo lưu tập trung trên máy chủ: mọi tài khoản thấy cùng một danh sách. Ngưỡng cảnh báo và kênh thông báo (email,
            webhook, Slack, Discord) đặt ở <Link to="/system/notifications">Hệ thống › Cảnh báo &amp; thông báo</Link>; cảnh báo liên quan nhau được gom thành
            sự cố ở <Link to="/monitor/incidents">Giám sát › Sự cố</Link>. Xác nhận, giao người, ghi chú và đóng cảnh báo làm trong hộp Xem chi tiết. Sự cố còn tiếp diễn sau khi đóng tay thì lượt giám sát sau sẽ mở cảnh báo mới.
          </p>
        }
      />
      {viewing && <AlertModal alert={viewing} users={users} canHandle={canHandle} onChanged={load} onClose={() => setViewing(null)} />}
    </>
  )
}
