import { useCallback, useEffect, useState } from 'react'
import TablePage from '../../../components/ui/TablePage'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import { PlanChanges, PolicyView } from '../../../components/intent/PolicyView'
import { toast } from '../../../components/ui/toast'
import { approveRequest, listApprovals, refreshIntents, rejectRequest, rollbackNote, setApprovalRequired, setRequestReason } from '../../../api/intents'
import { useAuth } from '../../../auth/useAuth'
import { useScope } from '../../../data/scope'
import { refreshAlertSummary } from '../../../data/useAlertWatcher'
import { RISK } from '../../../api/ai'
import { listMaintenance, scheduleRequest } from '../../../api/nms'
import { fmtTime } from '../../../utils/format'
import IntentResult from '../../../components/intent/IntentResult'
import { useCan } from '../../../auth/useCan'
import { useIntentView } from '../../../data/useIntentView'

// Giây -> chuỗi thời gian, không có thì —
const ts = (sec) => (sec ? fmtTime(sec * 1000) : '—')
const STATUS_BADGE = { pending: 'badge-warning', approved: 'badge-success', rejected: '', failed: 'badge-danger' }

// KT01: mức rủi ro dự kiến của thay đổi (AI chỉ phân cấp; người vẫn duyệt)
function RiskBadge({ risk, full = false }) {
  if (!risk) return null
  const r = RISK[risk.level] ?? { label: risk.level, badge: '' }
  return (
    <span title={full ? undefined : `AI (KT01): ${Math.round(risk.score * 100)}% — ${risk.reasons?.join('; ')}`}>
      <span className={'badge ' + r.badge}>{r.label}</span>
      {full && <span className="small muted"> {Math.round(risk.score * 100)}%{risk.interval && ` (90 %: ${Math.round(risk.interval[0] * 100)}–${Math.round(risk.interval[1] * 100)}%)`} · {risk.reasons?.join('; ')}{risk.model === 'prior' ? ' (hệ số tiên nghiệm)' : ''}</span>}
    </span>
  )
}

// Tên các nơi yêu cầu chạm tới
const placesText = (codes) => codes.map((c) => (c === '*' ? 'phần dùng chung' : c)).join(', ')

// Lý do người gửi trình bày; người gửi sửa được khi yêu cầu còn chờ duyệt
function Reason({ req, editable, onSaved }) {
  const [text, setText] = useState(req.reason ?? '')
  const [saving, setSaving] = useState(false)
  const save = async () => {
    setSaving(true)
    try {
      await setRequestReason(req.id, text)
      toast('Đã lưu lý do')
      onSaved()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setSaving(false)
    }
  }
  if (!editable) return req.reason ? <span className="request-reason">{req.reason}</span> : <span className="muted">Người gửi không ghi lý do</span>
  return (
    <div className="field" style={{ marginBottom: 0 }}>
      <textarea className="input" rows={2} maxLength={1000} value={text} aria-label="Lý do gửi người duyệt" placeholder="Vì sao cần thay đổi này, dùng cho việc gì, trong bao lâu" onChange={(e) => setText(e.target.value)} />
      <div><button type="button" className="btn btn-ghost btn-sm" disabled={saving || text.trim() === (req.reason ?? '')} onClick={save}>Lưu lý do</button></div>
    </div>
  )
}

// Hộp chi tiết yêu cầu thay đổi: lý do, các intent thêm / bỏ / đổi, duyệt hoặc từ chối
function RequestModal({ req, canApprove, mine, busy, onApprove, onReject, onSaved, onClose }) {
  const d = req.proposal?.diff ?? { added: [], removed: [], changed: [] }
  const line = (i) => <span><b>#{i.id}</b> {i.summary} <span className="muted">— “{i.text}”{!i.enabled && ' (đang tắt)'}</span></span>
  const pending = req.status === 'pending'
  const tunnels = req.proposal?.tunnels
  const restore = req.op === 'ipsec_restore'
  return (
    <Modal title={`Yêu cầu #${req.id}`} onClose={onClose} wide>
      <div className="modal-body">
        <dl className="kv">
          <dt>Mạng</dt><dd>{req.network_label}</dd>
          <dt>Người gửi</dt><dd>{req.username} <span className="muted small">({req.role ?? '—'}, phiên {req.sid?.slice(0, 6) ?? '—'}) · {ts(req.time)}</span></dd>
          <dt>Thao tác</dt><dd>{req.op_label}: {req.summary}{!req.apply && <span className="muted small"> — chỉ lưu, chưa áp dụng khi duyệt</span>}</dd>
          <dt>Lý do</dt><dd><Reason req={req} editable={mine && pending} onSaved={onSaved} /></dd>
          {req.outside?.length > 0 && (<><dt>Ngoài phạm vi</dt><dd>Chạm tới {placesText(req.outside)}, nơi người gửi không quản lý</dd></>)}
          {!tunnels && (<><dt>Dựa trên</dt><dd>{req.based_on ? `phiên bản #${req.based_on}` : 'lúc mạng chưa có cấu hình'}</dd></>)}
          {req.proposal?.risk && (<><dt>Rủi ro dự kiến <span className="ai-tag">KT01</span></dt><dd><RiskBadge risk={req.proposal.risk} full /></dd></>)}
          <dt>Trạng thái</dt>
          <dd>
            <span className={'badge ' + (STATUS_BADGE[req.status] ?? '')}>{req.status_label}</span>
            {req.reviewer && <span className="small muted"> {req.reviewer} · {ts(req.reviewed_at)}</span>}
            {req.revision_id && <span className="small"> → phiên bản #{req.revision_id}</span>}
            {req.note && <div className="small">{req.note}</div>}
          </dd>
        </dl>
        {req.stale && (
          <div className="msg msg-warning mt">
            Cấu hình của mạng đã đổi sau khi gửi (phiên bản #{req.based_on ?? '—'} → #{req.current_revision}). Khi duyệt, hệ thống chạy lại
            thao tác và kiểm tra với cấu hình mới; nếu thay đổi khác với nội dung dưới đây thì không duyệt được.
          </div>
        )}

        {tunnels ? (
          <>
            <h4 style={{ margin: '14px 0 8px' }}>{restore ? 'Đường hầm mã hóa lại khi duyệt' : 'Đường hầm bị chặn khi duyệt'}</h4>
            <p className="small">
              {restore
                ? 'Router được cấp lại chứng thư và khóa mới, các đường hầm này chạy lại.'
                : 'Các đường hầm này đang mã hóa lúc gửi yêu cầu; bị chặn đến khi khôi phục chứng thư ở SD-WAN › Mã hóa IPsec.'}
              {' '}Intent và phiên bản cấu hình không đổi.
            </p>
            {tunnels.length > 0
              ? <ul className="small" style={{ margin: '0 0 12px', paddingLeft: 18 }}>{tunnels.map((t) => <li key={t} style={{ color: restore ? 'var(--success)' : 'var(--danger)' }}>{restore ? '+' : '−'} {t}</li>)}</ul>
              : <p className="muted small">Không có đường hầm nào thay đổi.</p>}
          </>
        ) : (
          <>
            <h4 style={{ margin: '14px 0 8px' }}>Thay đổi intent</h4>
            {!d.added.length && !d.removed.length && !d.changed.length && <p className="muted small">Không có thay đổi.</p>}
            {d.added.map((i) => <div key={`a${i.id}`} className="msg msg-success">Thêm {line(i)}</div>)}
            {d.removed.map((i) => <div key={`r${i.id}`} className="msg msg-error">Bỏ {line(i)}</div>)}
            {d.changed.map((c) => (
              <div key={`c${c.after.id}`} className="msg msg-warning">
                Đổi <b>#{c.after.id}</b>:
                <div className="small">Trước: {c.before.summary}{!c.before.enabled && ' (tắt)'}</div>
                <div className="small">Sau: {c.after.summary}{!c.after.enabled && ' (tắt)'}</div>
              </div>
            ))}

            <h4 style={{ margin: '14px 0 8px' }}>Thay đổi trên mạng (theo chính sách đã dịch)</h4>
            <PlanChanges plan={req.proposal?.plan} />

            <h4 style={{ margin: '14px 0 8px' }}>Chính sách của cả mạng sau khi duyệt ({req.proposal?.enabled ?? 0}/{req.proposal?.intents ?? 0} intent bật)</h4>
            <PolicyView policy={req.proposal?.policy} />
          </>
        )}
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={onClose}>Đóng</button>
        {pending && (canApprove || mine) && (
          <button type="button" className="btn btn-ghost" disabled={!!busy} onClick={onReject}>{mine && !canApprove ? 'Rút lại' : 'Từ chối'}</button>
        )}
        {pending && canApprove && (
          <button type="button" className="btn" disabled={!!busy} onClick={onApprove}>
            <Icon name="check" size={14} /> {busy === `ok-${req.id}` ? 'Đang duyệt và triển khai...' : req.apply ? 'Duyệt và triển khai' : 'Duyệt (chỉ lưu)'}
          </button>
        )}
      </div>
    </Modal>
  )
}

// Thêm số 0 đằng trước cho đủ 2 chữ số
const pad = (n) => String(n).padStart(2, '0')
// Ngày giờ -> giá trị ô datetime-local
const toLocalInput = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`

// Hẹn giờ duyệt + triển khai; gợi ý giờ bắt đầu các lịch bảo trì sắp tới của mạng
function ScheduleModal({ req, onDone, onClose }) {
  const [at, setAt] = useState(() => toLocalInput(new Date(Date.now() + 3600 * 1000)))
  const [windows, setWindows] = useState([])
  const [error, setError] = useState('')
  useEffect(() => {
    listMaintenance(req.network, 30).then((d) => setWindows(d.items.filter((w) => ['upcoming', 'active'].includes(w.state)))).catch(() => {})
  }, [req.network])
  const submit = async (e) => {
    e.preventDefault()
    try {
      await scheduleRequest(req.id, new Date(at).getTime() / 1000)
      toast(`Đã hẹn duyệt + triển khai yêu cầu #${req.id} lúc ${new Date(at).toLocaleString('vi-VN')}`)
      onDone()
      onClose()
    } catch (err) {
      setError(err.message)
    }
  }
  return (
    <Modal title={`Hẹn giờ triển khai yêu cầu #${req.id}`} onClose={onClose}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <p className="small" style={{ marginTop: 0 }}>{req.summary}</p>
          <div className="field">
            <label htmlFor="sch-at">Duyệt và triển khai lúc</label>
            <input id="sch-at" className="input" type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} required />
          </div>
          {windows.length > 0 && (
            <div className="chips" style={{ marginBottom: 8 }}>
              {windows.map((w) => (
                <button key={w.id} type="button" className="chip" title={w.reason} onClick={() => setAt(toLocalInput(new Date(Math.max(w.start, Date.now() / 1000 + 60) * 1000)))}>
                  Lịch bảo trì {fmtTime(w.start * 1000)}
                </button>
              ))}
            </div>
          )}
          <p className="field-hint">Tới giờ, hệ thống duyệt thay bạn: chạy lại kiểm tra với cấu hình lúc đó, nội dung phải trùng với lúc gửi, rồi lưu phiên bản và triển khai, kiểm chứng, tự quay lui nếu không đạt. Không duyệt được thì mở cảnh báo (gửi qua kênh thông báo nếu có).</p>
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn">Hẹn giờ</button>
        </div>
      </form>
    </Modal>
  )
}

// Hộp từ chối yêu cầu kèm lý do
function RejectModal({ req, onConfirm, onClose }) {
  const [note, setNote] = useState('')
  return (
    <Modal title={`Từ chối yêu cầu #${req.id}`} onClose={onClose}>
      <div className="modal-body">
        <p className="small" style={{ marginBottom: 8 }}>{req.summary}</p>
        <div className="field">
          <label htmlFor="rej-note">Lý do (không bắt buộc)</label>
          <textarea id="rej-note" className="input" rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
        </div>
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
        <button type="button" className="btn btn-danger" onClick={() => { onConfirm(note); onClose() }}>Từ chối</button>
      </div>
    </Modal>
  )
}

// Danh sách yêu cầu thay đổi theo trạng thái
function Requests({ top, network, canApprove, onResult }) {
  const { user } = useAuth()
  const scope = useScope()
  const [status, setStatus] = useState('pending')
  const [state, setState] = useState({ data: null, error: '' })
  const [viewing, setViewing] = useState(null)
  const [rejecting, setRejecting] = useState(null)
  const [scheduling, setScheduling] = useState(null)
  const [busy, setBusy] = useState('')

  const reload = useCallback(
    () => listApprovals(network, status).then((data) => setState({ data, error: '' }), (e) => setState((s) => ({ ...s, error: e.message }))),
    [network, status],
  )
  useEffect(() => {
    reload()
    const t = setInterval(reload, 10000)
    return () => clearInterval(t)
  }, [reload])
  const { data, error } = state

  const act = async (k, fn) => {
    setBusy(k)
    try {
      return await fn()
    } catch (e) {
      toast(e.message, 'error')
      return null
    } finally {
      setBusy('')
      reload()
      refreshIntents()
      refreshAlertSummary()
    }
  }
  const approve = async (req) => {
    const r = await act(`ok-${req.id}`, () => approveRequest(req.id))
    if (!r) return
    setViewing(null)
    if (r.device) {
      toast(req.op === 'ipsec_restore'
        ? `Đã duyệt yêu cầu #${req.id}: mã hóa lại ${r.restored?.length ?? 0} cặp đường hầm của ${r.router}`
        : `Đã duyệt yêu cầu #${req.id}: chặn ${r.blocked?.length ?? 0} cặp đường hầm của ${r.router}`)
      return
    }
    onResult({ title: `Đã duyệt yêu cầu #${req.id}: ${req.summary}`, ...r, pending: false })
    if (r.rollback) toast(rollbackNote(r), 'error')
    else toast(`Đã duyệt yêu cầu #${req.id} → phiên bản #${r.revision}`)
  }
  const reject = async (req, note) => {
    const r = await act(`no-${req.id}`, () => rejectRequest(req.id, note))
    if (r) {
      setViewing(null)
      toast(`Đã ${req.username === user?.username && !canApprove ? 'rút lại' : 'từ chối'} yêu cầu #${req.id}`)
    }
  }
  const toggle = async () => {
    const on = !data?.required
    const r = await act('toggle', () => setApprovalRequired(on))
    if (r) toast(on ? 'Đã bật bước phê duyệt: thay đổi intent phải được duyệt mới triển khai' : 'Đã tắt bước phê duyệt: lưu xong là triển khai')
  }

  const isSuper = user?.role === 'super_admin'
  const mine = (r) => r.username === user?.username
  const needOther = (r) => mine(r) && data && !data.allow_self && !isSuper
  const review = (r) => canApprove && r.reviewable !== false
  const toReview = (r) => r.status === 'pending' && review(r) && !needOther(r)
  const requests = data?.requests ?? []
  const shown = requests.filter((r) => !scope.codes || !r.sites || mine(r) || toReview(r) || r.sites.some((c) => scope.codes.has(c)))
  const others = scope.code && !scope.locked ? requests.filter((r) => !shown.includes(r) && (!scope.allowed || r.sites.some((c) => scope.allowed.includes(c)))).length : 0
  const rows = shown.map((r) => [
    <b key="id">#{r.id}</b>,
    <span key="t" className="small nowrap">{ts(r.time)}</span>,
    <span key="u">{r.username}<div className="muted small">{r.role ?? ''}</div></span>,
    <span key="o" className="small">{r.op_label}{!r.apply && <div className="muted">chỉ lưu</div>}</span>,
    <span key="s" className="small">
      {r.summary}
      {r.sites?.length > 0 && <div className="muted">Chi nhánh: {placesText(r.sites)}</div>}
      {r.reason && <div className="request-reason clamp" title={r.reason}>Lý do: {r.reason}</div>}
      {r.outside?.length > 0 && <div><span className="badge badge-warning" title={`Chạm tới ${placesText(r.outside)}, nơi người gửi không quản lý`}>Ngoài phạm vi người gửi</span></div>}
      {r.proposal?.risk && <div><RiskBadge risk={r.proposal.risk} /></div>}
      {r.stale && <div style={{ color: 'var(--warning)' }}>Cấu hình đã đổi sau khi gửi — kiểm tra lại khi duyệt</div>}
    </span>,
    <span key="p" className="small nowrap">+{r.plan_counts.add} / −{r.plan_counts.remove}</span>,
    <span key="st" className="nowrap">
      <span className={'badge ' + (STATUS_BADGE[r.status] ?? '')} title={r.note || undefined}>{r.status_label}</span>
      {r.reviewer && <div className="muted small">{r.reviewer}{r.revision_id && ` → #${r.revision_id}`}</div>}
      {r.status === 'pending' && r.scheduled_at && (
        <div className="small" title={`Hẹn bởi ${r.scheduled_by}`}><span className="badge badge-primary">Hẹn {fmtTime(r.scheduled_at * 1000)}</span></div>
      )}
    </span>,
    <div key="a" className="row-actions">
      <button type="button" className="btn btn-ghost btn-sm" onClick={() => setViewing(r.id)}>Xem</button>
      {r.status === 'pending' && review(r) && !needOther(r) && (
        <button type="button" className="btn btn-sm" disabled={!!busy} onClick={() => approve(r)}>
          {busy === `ok-${r.id}` ? 'Đang duyệt...' : 'Duyệt'}
        </button>
      )}
      {r.status === 'pending' && review(r) && !needOther(r) && (r.scheduled_at ? (
        <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={() => act('sch', () => scheduleRequest(r.id, null)).then((x) => x && toast('Đã bỏ hẹn giờ'))}>Bỏ hẹn</button>
      ) : (
        <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={() => setScheduling(r)}>Hẹn giờ</button>
      ))}
      {r.status === 'pending' && (review(r) || mine(r)) && (
        <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={() => setRejecting(r)}>
          {mine(r) && (!review(r) || needOther(r)) ? 'Rút lại' : 'Từ chối'}
        </button>
      )}
    </div>,
  ])

  const viewingReq = data?.requests.find((r) => r.id === viewing)

  return (
    <>
      <TablePage
        top={
          <>
            {top}
            {others > 0 && (
              <p className="small muted" role="status" style={{ marginBottom: 12 }}>
                Đang xem {scope.label}, còn {others} yêu cầu ở nơi khác không hiện trong bảng.{' '}
                <button type="button" className="link-btn" onClick={() => scope.setScope('')}>Xem tất cả</button>
              </p>
            )}
          </>
        }
        columns={['Yêu cầu', 'Thời gian', 'Người gửi', 'Thao tác', 'Nội dung', 'Trên mạng', 'Trạng thái', '']}
        rows={rows}
        filters={
          <select className="input" aria-label="Lọc trạng thái" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="pending">Chờ duyệt</option>
            <option value="">Mọi trạng thái</option>
            <option value="approved">Đã duyệt</option>
            <option value="rejected">Từ chối</option>
            <option value="failed">Không duyệt được</option>
          </select>
        }
        emptyTitle={error || (data ? (status === 'pending' ? 'Không có yêu cầu nào đang chờ duyệt' : 'Không có yêu cầu nào') : 'Đang tải...')}
        extraActions={
          <>
            {isSuper && data && (
              <button type="button" role="switch" aria-checked={data.required} aria-label="Bước phê duyệt" className={'btn approval-toggle' + (data.required ? ' on' : '')} disabled={!!busy} onClick={toggle}
                title={data.required ? 'Bấm để tắt: lưu xong là triển khai ngay' : 'Bấm để bật: thay đổi phải được duyệt mới triển khai'}>
                <Icon name={data.required ? 'check' : 'x'} size={16} /> Phê duyệt: {data.required ? 'Bật' : 'Tắt'}
              </button>
            )}
            <button type="button" className="btn btn-ghost" onClick={reload}><Icon name="refresh" size={16} /> Tải lại</button>
          </>
        }
      />
      {viewingReq && (
        <RequestModal
          req={viewingReq}
          canApprove={review(viewingReq) && !needOther(viewingReq)}
          mine={mine(viewingReq)}
          busy={busy}
          onApprove={() => approve(viewingReq)}
          onReject={() => setRejecting(viewingReq)}
          onSaved={reload}
          onClose={() => setViewing(null)}
        />
      )}
      {rejecting && <RejectModal req={rejecting} onConfirm={(note) => reject(rejecting, note)} onClose={() => setRejecting(null)} />}
      {scheduling && <ScheduleModal req={scheduling} onDone={() => { reload(); refreshIntents() }} onClose={() => setScheduling(null)} />}
    </>
  )
}

// Trang Yêu cầu thay đổi
export default function RequestsPage() {
  const { key, last, setLast } = useIntentView()
  const canApprove = useCan('config.approve')
  const result = <IntentResult result={last} onClose={() => setLast(null)} />
  if (!key) return <div className="page">{result}</div>
  return <Requests key={key} top={result} network={key} canApprove={canApprove} onResult={setLast} />
}
