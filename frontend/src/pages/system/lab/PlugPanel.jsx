import { useState } from 'react'
import { Link } from 'react-router-dom'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import { toast } from '../../../components/ui/toast'
import { plugDevice, unplugDevice } from '../../../api/nms'
import { ONBOARD_STATUS, useOnboarding } from '../../../data/useOnboarding'
import ParentOptions from '../../../components/network/ParentOptions'

const PLUGGED = ['pending', 'rejected', 'active']

// Mạng mô phỏng: kỹ thuật viên cắm switch mới (chưa cấu hình) vào mạng đang chạy, hoặc rút thiết bị ra
export default function PlugPanel({ network }) {
  const { data, error, reload } = useOnboarding(network)
  const [f, setF] = useState({ parent: '', serial: '', hosts: 2 })
  const [busy, setBusy] = useState(false)
  const [unplugging, setUnplugging] = useState(null)
  const plugged = (data?.items ?? []).filter((r) => PLUGGED.includes(r.status))
  const set = (k) => (e) => setF({ ...f, [k]: k === 'serial' ? e.target.value.toUpperCase() : e.target.value })
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    try {
      const res = await plugDevice({ network, parent: f.parent, serial: f.serial || null, hosts: Number(f.hosts) })
      const st = res.item?.status
      toast(st === 'active' ? `${res.serial} khớp khai báo trước: đã tự cấu hình (ZTP)` : `Đã cắm ${res.serial} vào ${f.parent}, chờ duyệt`)
      setF({ ...f, serial: '' })
      reload()
    } catch (err) {
      toast(err.message, 'error')
    }
    setBusy(false)
  }
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-head">
        <div>
          <h2>Cắm thiết bị mới</h2>
          <p>
            Mô phỏng kỹ thuật viên cắm một switch chưa cấu hình (kèm vài máy) vào cổng trống của switch đang có. Hệ thống phát hiện
            qua ONOS hoặc LLDP và đưa thiết bị vào danh sách chờ duyệt ở <Link to="/network/onboarding">Hạ tầng › Tiếp nhận thiết bị</Link>;
            nhập đúng serial đã khai báo trước để thử tự cấu hình (ZTP).
          </p>
        </div>
      </div>
      <div className="card-body">
        <form className="inline-fields" onSubmit={submit}>
          <div className="field" style={{ minWidth: 220 }}>
            <label htmlFor="pg-parent">Cắm vào switch</label>
            <select id="pg-parent" className="input" value={f.parent} onChange={set('parent')} required>
              <option value="" disabled>Chọn switch</option>
              <ParentOptions parents={data?.parents ?? []} />
            </select>
          </div>
          <div className="field" style={{ width: 200 }}>
            <label htmlFor="pg-serial">Số serial</label>
            <input id="pg-serial" className="input mono" placeholder="Trống: tự sinh" value={f.serial} onChange={set('serial')}
              pattern="[A-Z0-9][A-Z0-9\-]{3,19}" title="4–20 ký tự: chữ in hoa, chữ số, dấu gạch ngang" />
          </div>
          <div className="field" style={{ width: 150 }}>
            <label htmlFor="pg-hosts">Máy phía sau</label>
            <select id="pg-hosts" className="input" value={f.hosts} onChange={set('hosts')}>
              {[0, 1, 2, 3, 4].map((n) => <option key={n} value={n}>{n} máy</option>)}
            </select>
          </div>
          <div className="field" style={{ alignSelf: 'flex-end' }}>
            <button type="submit" className="btn" disabled={busy || !data?.running}>{busy ? 'Đang cắm...' : 'Cắm vào mạng'}</button>
          </div>
        </form>
        {(error || (data?.note && data.running)) && <p className="field-error">{error || data.note}</p>}
        {plugged.length > 0 && (
          <div className="table-wrap" style={{ marginTop: 12 }}>
            <table className="table">
              <thead><tr><th>Serial</th><th>Trạng thái</th><th>Vị trí</th><th>Máy phía sau</th><th /></tr></thead>
              <tbody>
                {plugged.map((r) => (
                  <tr key={r.id}>
                    <td className="mono">{r.serial}{r.name && <div className="muted small">{r.name}</div>}</td>
                    <td>
                      <span className={'badge ' + ONBOARD_STATUS[r.status][0]}>{ONBOARD_STATUS[r.status][1]}</span>
                      {r.status === 'pending' && r.note && <div className="small text-warn" style={{ maxWidth: 360 }}>{r.note}</div>}
                    </td>
                    <td className="small"><span className="mono">{r.port}</span> của {r.parent}</td>
                    <td className="small mono">{r.hosts.map((h) => `${h.name} ${h.ip ? h.ip.split('/')[0] : '(chưa có IP)'}`).join(' · ') || '—'}</td>
                    <td><button type="button" className="btn btn-ghost btn-sm" onClick={() => setUnplugging(r)}>Rút ra</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {unplugging && (
        <ConfirmModal
          title="Rút thiết bị khỏi mạng"
          message={`Rút ${unplugging.serial}${unplugging.name ? ` (${unplugging.name})` : ''} khỏi cổng ${unplugging.port} của ${unplugging.parent}, kèm ${unplugging.hosts.length} máy phía sau.${unplugging.status === 'active' ? ' Thiết bị đã duyệt sẽ biến mất khỏi sơ đồ và hệ thống áp dụng lại intent.' : ''}`}
          confirmLabel="Rút ra"
          onConfirm={async () => {
            try {
              await unplugDevice(network, unplugging.id)
              toast(`Đã rút ${unplugging.serial}`)
              reload()
            } catch (e) {
              toast(e.message, 'error')
            }
          }}
          onClose={() => setUnplugging(null)}
        />
      )}
    </div>
  )
}
