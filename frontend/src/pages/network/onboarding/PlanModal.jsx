import { useState } from 'react'
import Modal from '../../../components/ui/Modal'
import { toast } from '../../../components/ui/toast'
import { planDevice } from '../../../api/nms'
import ParentOptions from '../../../components/network/ParentOptions'
import VlanField, { VlanHint } from './VlanField'

// Khai báo trước thiết bị sắp lắp: serial, switch cha, tên, nhãn sẽ đặt và VLAN cho máy phía sau
export default function PlanModal({ network, parents, onSaved, onClose }) {
  const [f, setF] = useState({ serial: '', parent: '', name: '', label: '', vlan: '' })
  const [named, setNamed] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const at = parents.find((p) => p.id === f.parent)
  const needVlan = Boolean(at?.vlans?.length)
  const set = (k) => (e) => {
    const value = e.target.value
    if (k === 'name') setNamed(true)
    if (k === 'parent') {
      const next = parents.find((p) => p.id === value)
      setF({ ...f, parent: value, name: named ? f.name : next?.suggest ?? '', vlan: next?.vlan ?? '' })
      return
    }
    setF({ ...f, [k]: k === 'serial' ? value.toUpperCase() : value })
  }
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    try {
      await planDevice({ network, ...f, label: f.label || null, vlan: needVlan ? Number(f.vlan) : null })
      toast(`Đã khai báo trước ${f.serial}`)
      onSaved()
      onClose()
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }
  return (
    <Modal title="Khai báo thiết bị sắp lắp" onClose={onClose}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <p className="field-hint" style={{ marginBottom: 12 }}>
            Ghi trước số serial của switch sắp gửi tới chi nhánh. Khi kỹ thuật viên cắm thiết bị có đúng serial này vào đúng switch
            cha, hệ thống tự đặt tên, nạp cấu hình và đưa vào sơ đồ (ZTP) mà không cần duyệt. Cắm sai chỗ, hoặc máy phía sau không
            ping được gateway của VLAN đã chọn, thì vẫn chờ duyệt.
          </p>
          <div className="field">
            <label htmlFor="pl-serial">Số serial</label>
            <input id="pl-serial" className="input mono" placeholder="vd. FOC2412X0AB" value={f.serial} onChange={set('serial')}
              pattern="[A-Z0-9][A-Z0-9\-]{3,19}" title="4–20 ký tự: chữ in hoa, chữ số, dấu gạch ngang" required />
          </div>
          <div className="field">
            <label htmlFor="pl-parent">Sẽ cắm vào switch</label>
            <select id="pl-parent" className="input" value={f.parent} onChange={set('parent')} required>
              <option value="" disabled>Chọn switch cha</option>
              <ParentOptions parents={parents} />
            </select>
          </div>
          {needVlan && (
            <VlanField id="pl-vlan" parent={at} value={f.vlan} onChange={(vid) => setF({ ...f, vlan: vid })}>
              <VlanHint parent={at} value={f.vlan} />
            </VlanField>
          )}
          <div className="inline-fields">
            <div className="field" style={{ width: 160 }}>
              <label htmlFor="pl-name">Tên thiết bị</label>
              <input id="pl-name" className="input mono" placeholder="vd. c6acc5" value={f.name} onChange={set('name')}
                pattern="[a-z][a-z0-9]{1,9}" title="2–10 chữ thường hoặc chữ số, bắt đầu bằng chữ" required />
            </div>
            <div className="field" style={{ flex: 1 }}>
              <label htmlFor="pl-label">Nhãn hiển thị</label>
              <input id="pl-label" className="input" placeholder="vd. Access 5 (tầng 3 tòa B)" value={f.label} onChange={set('label')} maxLength={60} />
            </div>
          </div>
          <p className="field-hint">Tên gợi ý theo quy ước của sơ đồ (c&lt;số campus&gt;acc&lt;số&gt;), đổi được.</p>
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn" disabled={busy}>Khai báo</button>
        </div>
      </form>
    </Modal>
  )
}
