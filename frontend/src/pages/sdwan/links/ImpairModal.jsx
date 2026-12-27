import { useState } from 'react'
import Modal from '../../../components/ui/Modal'
import { toast } from '../../../components/ui/toast'
import { impairWan } from '../../../api/sdwan'
import { shapingText } from '../sdwanFormat'

// Hộp làm xấu đường WAN (trễ, jitter, mất gói)
export default function ImpairModal({ site, link, onClose, onDone }) {
  const [f, setF] = useState({ delay: '', jitter: '', loss: '' })
  const [busy, setBusy] = useState(false)
  const num = (v) => (v === '' ? null : Number(v))
  const run = async (reset) => {
    setBusy(true)
    try {
      await impairWan(reset ? { site, wan: link.wan, reset: true } : { site, wan: link.wan, delay: num(f.delay), jitter: num(f.jitter), loss: num(f.loss) })
      toast(reset ? `Đã trả ${link.label} của ${site} về thông số ban đầu` : `Đã giả lập ${link.label} của ${site} kém đi`, reset ? 'success' : 'warning')
      onDone()
      onClose()
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })
  return (
    <Modal title={`Giả lập đường ${link.label} của ${site}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); run(false) }}>
        <div className="modal-body">
          <p className="small muted" style={{ marginTop: 0 }}>
            Đổi thông số netem trên đoạn {site} – nhà mạng (áp cho cả hai chiều): RTT tăng khoảng 2 × độ trễ nhập vào. Đang đặt: {shapingText(link.last?.shaping)}.
            Ô để trống giữ nguyên. Vòng SD-WAN sẽ đo lại và chuyển đường nếu không còn đạt SLA.
          </p>
          <div className="form-grid">
            <div className="field"><label htmlFor="im-d">Độ trễ một chiều (ms)</label><input id="im-d" className="input" type="number" min="0" max="2000" value={f.delay} onChange={set('delay')} placeholder="vd. 100" /></div>
            <div className="field"><label htmlFor="im-j">Jitter (ms)</label><input id="im-j" className="input" type="number" min="0" max="1000" value={f.jitter} onChange={set('jitter')} /></div>
            <div className="field"><label htmlFor="im-l">Mất gói (%)</label><input id="im-l" className="input" type="number" min="0" max="100" step="0.1" value={f.loss} onChange={set('loss')} /></div>
          </div>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => run(true)}>Trả về ban đầu</button>
          <button type="submit" className="btn" disabled={busy || (f.delay === '' && f.jitter === '' && f.loss === '')}>Áp dụng</button>
        </div>
      </form>
    </Modal>
  )
}
