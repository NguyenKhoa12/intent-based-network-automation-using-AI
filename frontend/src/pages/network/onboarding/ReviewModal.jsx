import { useState } from 'react'
import { Link } from 'react-router-dom'
import Modal from '../../../components/ui/Modal'
import { toast } from '../../../components/ui/toast'
import { approveDevice, rejectDevice, removeOnboarding } from '../../../api/nms'
import { netLink } from '../../../config/site'
import { ONBOARD_STATUS } from '../../../data/useOnboarding'
import { fmtTime } from '../../../utils/format'
import VlanField, { VlanHint } from './VlanField'

// Giây -> chuỗi thời gian, không có thì —
const ts = (sec) => (sec ? fmtTime(sec * 1000) : '—')

// Cuộn tới dòng báo lỗi khi nó vừa hiện, kẻo bị khuất dưới phần cuộn của hộp
const reveal = (el) => el?.scrollIntoView({ block: 'nearest' })

// Thông tin một thiết bị trong danh sách tiếp nhận
function Facts({ r, vlan, zones, hideNote }) {
  const zone = zones.find((z) => z.vlan === r.vlan)
  return (
    <dl className="kv small">
      <dt>Số serial</dt><dd className="mono">{r.serial}</dd>
      {r.model && <><dt>Mẫu thiết bị</dt><dd>{r.model}</dd></>}
      {r.status === 'planned' ? (
        <><dt>Sẽ cắm vào</dt><dd>{r.plan_parent}</dd></>
      ) : (
        <>
          <dt>Cắm vào</dt>
          <dd>{r.parent ? <>cổng <span className="mono">{r.port}</span> của <b>{r.parent}</b></> : '—'}</dd>
          <dt>Phát hiện qua</dt>
          <dd>{r.sdn ? 'ONOS thấy switch lạ nối vào controller (chi nhánh SDN)' : `${r.parent ?? 'Switch cha'} thấy hàng xóm LLDP mới ở cổng ${r.port ?? ''}`}</dd>
          {r.plan_parent && r.plan_parent !== r.parent && <><dt>Khai báo trước</dt><dd className="text-warn">cắm vào {r.plan_parent}</dd></>}
        </>
      )}
      <dt>Chi nhánh</dt><dd>{r.site ?? '—'}</dd>
      {['pending', 'rejected'].includes(r.status) && (
        <><dt>Cổng phía switch cha</dt><dd>{r.status === 'pending' ? `VLAN cách ly ${vlan}: thiết bị và máy phía sau chưa ra được mạng` : 'Đã tắt'}</dd></>
      )}
      {r.vlan && <><dt>VLAN máy phía sau</dt><dd>{r.vlan}{zone ? ` · ${zone.label}` : ''}</dd></>}
      {r.hosts.length > 0 && (
        <>
          <dt>Máy phía sau</dt>
          <dd>{r.hosts.map((h) => <div key={h.name}><span className="mono">{h.name}</span> · {h.label} · {h.ip ? <span className="mono">{h.ip}</span> : 'chưa có IP'}{h.mac ? <span className="muted mono"> · {h.mac}</span> : null}</div>)}</dd>
        </>
      )}
      {r.created_by && <><dt>Khai báo bởi</dt><dd>{r.created_by} · {ts(r.created_at)}</dd></>}
      {r.status !== 'planned' && <><dt>Thấy lần cuối</dt><dd>{ts(r.seen_at)}</dd></>}
      {r.decided_by && (
        <><dt>{r.status === 'rejected' ? 'Từ chối bởi' : 'Duyệt bởi'}</dt><dd>{r.auto ? 'Tự cấu hình (ZTP) · ' : ''}{r.decided_by} · {ts(r.decided_at)}</dd></>
      )}
      {r.note && !hideNote && <><dt>Ghi chú</dt><dd>{r.note}</dd></>}
    </dl>
  )
}

// Hộp xem chi tiết, duyệt / từ chối thiết bị mới hoặc xóa dòng khai báo trước / đã rút
export default function ReviewModal({ network, item: r, parents, vlan, canWrite, canApprove, onChanged, onClose }) {
  const at = parents.find((p) => p.id === (r.parent ?? r.plan_parent))
  const zones = at?.vlans ?? []
  const needVlan = zones.length > 0 && r.hosts.length > 0
  const planned = zones.some((z) => z.vlan === r.vlan) ? r.vlan : null
  const [f, setF] = useState({ name: r.name || at?.suggest || '', label: r.label || '', vlan: planned ?? at?.vlan ?? '' })
  const [rejecting, setRejecting] = useState(false)
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [badge, label] = ONBOARD_STATUS[r.status] ?? ['', r.status]
  const canDecide = canApprove && ['pending', 'rejected'].includes(r.status)
  const run = async (fn, done) => {
    setBusy(true)
    setError('')
    try {
      const res = await fn()
      toast(done(res))
      onChanged()
      onClose()
    } catch (err) {
      setError(err.message)
      onChanged()
    }
    setBusy(false)
  }
  const approve = (e) => {
    e.preventDefault()
    const body = { name: f.name, label: f.label || null, vlan: needVlan ? Number(f.vlan) : null }
    run(() => approveDevice(network, r.id, body), (res) => {
      const a = res.apply
      const pinged = res.check?.reached ? `, ${res.check.rows.length} máy ở VLAN ${body.vlan} đều ping được gateway ${res.check.rows[0]?.gw}` : ''
      return `Đã duyệt ${r.serial} → ${f.name}${pinged}` + (a?.applied ? `, áp dụng lại ${a.ok ?? 0}/${a.total ?? 0} intent` : '')
    })
  }
  return (
    <Modal title={r.label || r.name || `Thiết bị ${r.serial}`} onClose={onClose} wide>
      <form onSubmit={approve}>
        <div className="modal-body">
          <p>
            <span className={'badge ' + badge}>{label}</span>
            {r.auto && <> <span className="badge badge-primary">Tự cấu hình (ZTP)</span></>}
          </p>
          {r.status === 'pending' && (
            <p className="mt">
              Switch này vừa được cắm vào mạng và chưa có cấu hình. Kiểm tra serial, vị trí cắm với phiếu lắp đặt rồi duyệt: hệ thống đặt
              tên, nạp cấu hình (luật nền ONOS hoặc switch tự học, trunk VLAN theo intent), bỏ VLAN cách ly, đưa vào sơ đồ, giám sát, sao
              lưu cấu hình và áp dụng lại intent. Thiết bị lạ thì từ chối để tắt cổng.
            </p>
          )}
          <div style={{ marginTop: 12 }}><Facts r={r} vlan={vlan} zones={zones} hideNote={Boolean(error)} /></div>
          {canDecide && !rejecting && (
            <div className="inline-fields" style={{ marginTop: 16 }}>
              <div className="field" style={{ width: 160 }}>
                <label htmlFor="rv-name">Tên thiết bị</label>
                <input id="rv-name" className="input mono" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })}
                  pattern="[a-z][a-z0-9]{1,9}" title="2–10 chữ thường hoặc chữ số, bắt đầu bằng chữ" required />
              </div>
              {needVlan && <VlanField id="rv-vlan" parent={at} value={f.vlan} onChange={(vid) => setF({ ...f, vlan: vid })} />}
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="rv-label">Nhãn hiển thị</label>
                <input id="rv-label" className="input" placeholder="vd. Access 5 (tầng 3 tòa B)" value={f.label} maxLength={60}
                  onChange={(e) => setF({ ...f, label: e.target.value })} />
              </div>
            </div>
          )}
          {canDecide && !rejecting && needVlan && (
            <VlanHint parent={at} hosts={r.hosts.length} value={f.vlan} />
          )}
          {rejecting && (
            <div className="field" style={{ marginTop: 16 }}>
              <label htmlFor="rv-note">Lý do từ chối</label>
              <input id="rv-note" className="input" placeholder="vd. Không có trong phiếu lắp đặt" value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
              <p className="field-hint">Hệ thống tắt cổng {r.port} của {r.parent}; thiết bị nằm đó tới khi kỹ thuật viên rút ra.</p>
            </div>
          )}
          {!canApprove && ['pending', 'rejected'].includes(r.status) && (
            <p className="field-hint" style={{ marginTop: 12 }}>Cần quyền duyệt thay đổi (Network Admin hoặc Super Admin) để duyệt hay từ chối.</p>
          )}
          {error && <p className="field-error" ref={reveal}>{error}</p>}
        </div>
        <div className="modal-foot">
          {r.status === 'active' && r.name && (
            <Link className="btn btn-ghost" to={netLink('/network/devices', null, { device: r.name })}>Mở màn hình thiết bị</Link>
          )}
          {canWrite && ['planned', 'removed'].includes(r.status) && (
            <button type="button" className="btn btn-ghost" disabled={busy}
              onClick={() => run(() => removeOnboarding(network, r.id), () => `Đã xóa ${r.serial} khỏi danh sách`)}>
              {r.status === 'planned' ? 'Bỏ khai báo' : 'Xóa khỏi danh sách'}
            </button>
          )}
          <span style={{ flex: 1 }} />
          <button type="button" className="btn btn-ghost" onClick={rejecting ? () => setRejecting(false) : onClose}>{rejecting ? 'Quay lại' : 'Đóng'}</button>
          {canDecide && r.status === 'pending' && !rejecting && (
            <button type="button" className="btn btn-danger" disabled={busy} onClick={() => setRejecting(true)}>Từ chối</button>
          )}
          {rejecting && (
            <button type="button" className="btn btn-danger" disabled={busy}
              onClick={() => run(() => rejectDevice(network, r.id, note || null), () => `Đã từ chối ${r.serial}, cổng ${r.port} đã tắt`)}>
              Từ chối và tắt cổng
            </button>
          )}
          {canDecide && !rejecting && <button type="submit" className="btn" disabled={busy}>{busy ? (needVlan ? 'Đang cấu hình, ping thử...' : 'Đang cấu hình...') : 'Duyệt'}</button>}
        </div>
      </form>
    </Modal>
  )
}
