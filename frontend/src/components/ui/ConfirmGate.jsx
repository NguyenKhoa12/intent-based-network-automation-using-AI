import { useEffect, useState } from 'react'
import Modal from './Modal'
import { registerAsker } from './askConfirm'

// Hộp xác nhận chung: hiện các điểm máy chủ bắt xác nhận trước khi lưu một thay đổi
export default function ConfirmGate() {
  const [ask, setAsk] = useState(null)
  const [read, setRead] = useState(false)
  useEffect(() => registerAsker((items) => new Promise((resolve) => {
    setRead(false)
    setAsk({ items, resolve })
  })), [])
  if (!ask) return null
  const close = (ok) => {
    ask.resolve(ok)
    setAsk(null)
  }
  return (
    <Modal title="Cần xác nhận trước khi lưu" onClose={() => close(false)}>
      <div className="modal-body">
        <div className="msg msg-warning" role="alert">
          <ul style={{ margin: 0, paddingLeft: 18 }}>{ask.items.map((c) => <li key={c.text}>{c.text}</li>)}</ul>
        </div>
        <label className="check-label mt"><input type="checkbox" checked={read} onChange={(e) => setRead(e.target.checked)} /> Tôi đã đọc và vẫn muốn làm</label>
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={() => close(false)}>Hủy, không thay đổi gì</button>
        <button type="button" className="btn" disabled={!read} onClick={() => close(true)}>Tiếp tục</button>
      </div>
    </Modal>
  )
}
