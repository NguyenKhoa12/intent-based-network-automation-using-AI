import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import TablePage from '../../../components/ui/TablePage'
import Modal from '../../../components/ui/Modal'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import { toast } from '../../../components/ui/toast'
import { useCan } from '../../../auth/useCan'
import { useIntents } from '../../../api/intents'
import { addMaintenance, cancelMaintenance, listMaintenance } from '../../../api/nms'
import { fmtDuration, fmtTime } from '../../../utils/format'

// Giây -> chuỗi thời gian
const ts = (sec) => fmtTime(sec * 1000)

const MSTATE = { active: ['badge-warning', 'Đang diễn ra'], upcoming: ['badge-primary', 'Sắp tới'], done: ['badge-success', 'Đã xong'], cancelled: ['', 'Đã hủy'] }
// Thêm số 0 đằng trước cho đủ 2 chữ số
const pad = (n) => String(n).padStart(2, '0')
// Ngày giờ -> giá trị ô datetime-local
const toLocalInput = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`

// Hộp tạo lịch bảo trì
function MaintenanceModal({ networks, onSaved, onClose }) {
  const [f, setF] = useState({ network: '', start: toLocalInput(new Date()), minutes: 60, reason: '', mute: true, pause_fix: true })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    try {
      const start = new Date(f.start).getTime() / 1000
      await addMaintenance({ network: f.network || null, start, end: start + Number(f.minutes) * 60, reason: f.reason, mute: f.mute, pause_fix: f.pause_fix })
      toast('Đã đặt lịch bảo trì')
      onSaved()
      onClose()
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }
  return (
    <Modal title="Đặt lịch bảo trì" onClose={onClose}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <div className="field">
            <label htmlFor="mt-net">Mạng</label>
            <select id="mt-net" className="input" value={f.network} onChange={set('network')}>
              <option value="">Mọi mạng</option>
              {networks.map((n) => <option key={n.key} value={n.key}>{n.label}</option>)}
            </select>
          </div>
          <div className="inline-fields">
            <div className="field" style={{ flex: 1 }}>
              <label htmlFor="mt-start">Bắt đầu</label>
              <input id="mt-start" className="input" type="datetime-local" value={f.start} onChange={set('start')} required />
            </div>
            <div className="field" style={{ width: 140 }}>
              <label htmlFor="mt-min">Kéo dài (phút)</label>
              <input id="mt-min" className="input" type="number" min="5" max="4320" value={f.minutes} onChange={set('minutes')} required />
            </div>
          </div>
          <div className="field">
            <label htmlFor="mt-reason">Lý do</label>
            <input id="mt-reason" className="input" placeholder="vd. Thay switch tầng 2 tòa A, nâng cấp đường MPLS CN3" value={f.reason} onChange={set('reason')} required />
          </div>
          <label className="check"><input type="checkbox" checked={f.mute} onChange={set('mute')} /> Không gửi thông báo ra ngoài (email, webhook, Slack, Discord)</label>
          <label className="check"><input type="checkbox" checked={f.pause_fix} onChange={set('pause_fix')} /> Tạm dừng tự khắc phục lệch cấu hình (vòng Assurance chỉ phát hiện)</label>
          <p className="field-hint">Hết giờ bảo trì, phần cấu hình còn lệch khỏi intent sẽ được vòng Assurance xử lý như thường (tự sửa về đúng intent) — muốn giữ thay đổi thì sửa intent.</p>
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn" disabled={busy}>Đặt lịch</button>
        </div>
      </form>
    </Modal>
  )
}

// Trang Lịch bảo trì
export default function MaintenancePage() {
  const canSystem = useCan('settings.system')
  const intentData = useIntents()
  const networks = useMemo(() => (intentData?.networks ?? []).filter((n) => n.key !== 'legacy'), [intentData])
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [confirm, setConfirm] = useState(null)
  const load = useCallback(() => listMaintenance(null, 90).then((d) => { setData(d.items); setError('') }, (e) => setError(e.message)), [])
  useEffect(() => {
    load()
    const t = setInterval(load, 30000)
    return () => clearInterval(t)
  }, [load])

  const rows = (data ?? []).map((w) => [
    <span key="s" className={'badge ' + MSTATE[w.state][0]}>{MSTATE[w.state][1]}</span>,
    w.network_label,
    <span key="t" className="small nowrap">{ts(w.start)} → {ts(w.end)}<div className="muted">{fmtDuration((w.end - w.start) * 1000)}</div></span>,
    w.reason,
    <span key="f" className="small">{[w.mute && 'Không gửi thông báo', w.pause_fix && 'Tạm dừng tự khắc phục'].filter(Boolean).join(' · ') || '—'}</span>,
    <span key="b" className="small">{w.created_by}{w.cancelled_by ? <div className="muted">kết thúc bởi {w.cancelled_by}</div> : null}</span>,
    ['active', 'upcoming'].includes(w.state) ? (
      <button key="a" type="button" className="btn btn-ghost btn-sm" disabled={!canSystem} onClick={() => setConfirm(w)}>{w.state === 'active' ? 'Kết thúc ngay' : 'Hủy'}</button>
    ) : '',
  ])
  return (
    <>
      <TablePage
        columns={['Trạng thái', 'Mạng', 'Thời gian', 'Lý do', 'Trong giờ bảo trì', 'Người đặt', '']}
        rows={rows}
        actionLabel={canSystem ? 'Đặt lịch bảo trì' : undefined}
        onAction={() => setAdding(true)}
        emptyTitle={error || (data ? 'Chưa có lịch bảo trì' : 'Đang tải...')}
        emptyHint="Báo trước khung giờ sẽ chủ động thay đổi / bảo dưỡng mạng để hệ thống không gửi thông báo và không sửa đè trong lúc làm."
        note={<p>Lịch bảo trì 90 ngày gần đây. Có thể kết hợp với <Link to="/changes/requests">hẹn giờ triển khai</Link> một yêu cầu thay đổi đã duyệt vào đúng khung giờ bảo trì.</p>}
      />
      {adding && <MaintenanceModal networks={networks} onSaved={load} onClose={() => setAdding(false)} />}
      {confirm && (
        <ConfirmModal
          title={confirm.state === 'active' ? 'Kết thúc bảo trì' : 'Hủy lịch bảo trì'}
          message={`${confirm.reason} — ${confirm.state === 'active' ? 'kết thúc ngay: thông báo và tự khắc phục hoạt động lại như thường.' : 'hủy lịch chưa diễn ra.'}`}
          confirmLabel={confirm.state === 'active' ? 'Kết thúc' : 'Hủy lịch'}
          danger={false}
          onConfirm={async () => {
            try {
              await cancelMaintenance(confirm.id)
              toast('Đã cập nhật lịch bảo trì')
              load()
            } catch (e) {
              toast(e.message, 'error')
            }
          }}
          onClose={() => setConfirm(null)}
        />
      )}
    </>
  )
}
