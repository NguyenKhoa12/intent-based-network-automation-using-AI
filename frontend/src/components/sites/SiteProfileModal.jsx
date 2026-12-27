import { useState } from 'react'
import Modal from '../ui/Modal'
import { toast } from '../ui/toast'
import { refreshSites, updateSite } from '../../api/sites'

const FIELDS = [
  ['name', 'Tên chi nhánh', 'text', 80],
  ['city', 'Thành phố', 'text', 60],
  ['country', 'Quốc gia', 'text', 60],
  ['address', 'Địa chỉ', 'text', 200],
  ['contact', 'Người phụ trách', 'text', 80],
  ['phone', 'Điện thoại', 'tel', 30],
  ['email', 'Email liên hệ', 'email', 120],
]

// Hộp sửa hồ sơ chi nhánh
export default function SiteProfileModal({ site, countries, onClose, onSaved }) {
  const [f, setF] = useState(() => Object.fromEntries([...FIELDS.map(([k]) => k), 'note'].map((k) => [k, site[k] ?? ''])))
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    try {
      const r = await updateSite(site.code, f)
      toast(`Đã lưu hồ sơ ${site.code}`)
      refreshSites()
      onSaved?.(r)
      onClose()
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }

  return (
    <Modal title={`Hồ sơ chi nhánh ${site.code}`} onClose={onClose} wide>
      <form onSubmit={submit}>
        <div className="modal-body">
          <div className="form-grid">
            {FIELDS.map(([k, label, type, max]) => (
              <div className="field" key={k}>
                <label htmlFor={`sp-${k}`}>{label}</label>
                <input id={`sp-${k}`} className="input" type={type} maxLength={max} value={f[k]} onChange={set(k)}
                  list={k === 'country' ? 'sp-countries' : undefined} />
              </div>
            ))}
            <div className="field full">
              <label htmlFor="sp-note">Ghi chú</label>
              <textarea id="sp-note" className="input" rows={2} maxLength={500} value={f.note} onChange={set('note')} />
            </div>
          </div>
          <datalist id="sp-countries">{(countries ?? []).map((c) => <option key={c} value={c} />)}</datalist>
          <p className="field-hint">Mã site {site.code}, loại site, kiến trúc LAN và đường WAN theo sơ đồ mạng (file topo), không sửa ở đây. Để trống một ô để về giá trị mặc định.</p>
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn" disabled={busy}>{busy ? 'Đang lưu...' : 'Lưu hồ sơ'}</button>
        </div>
      </form>
    </Modal>
  )
}
