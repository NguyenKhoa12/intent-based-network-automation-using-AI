import { useCallback, useEffect, useState } from 'react'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { changePassword, createToken, listTokens, revokeToken } from '../../../api/nms'
import { useAuth } from '../../../auth/useAuth'
import { useCan } from '../../../auth/useCan'
import { fmtTime } from '../../../utils/format'
import { Card, Row, SettingsPage } from '../../../components/ui/Settings'

// Hộp đổi mật khẩu
function PasswordModal({ onClose }) {
  const [f, setF] = useState({ current: '', next: '', confirm: '' })
  const [error, setError] = useState('')
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  const { refresh } = useAuth()
  const submit = async (e) => {
    e.preventDefault()
    if (f.next.length < 8) return setError('Mật khẩu mới cần ít nhất 8 ký tự.')
    if (f.next !== f.confirm) return setError('Nhập lại mật khẩu không khớp.')
    if (f.next === f.current) return setError('Mật khẩu mới phải khác mật khẩu hiện tại.')
    try {
      await changePassword(f.current, f.next)
      await refresh()
      toast('Đã đổi mật khẩu. Các phiên đăng nhập khác của bạn đã bị đóng.')
      onClose()
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <Modal title="Đổi mật khẩu" onClose={onClose}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <div className="field"><label htmlFor="pw-cur">Mật khẩu hiện tại</label><input id="pw-cur" className="input" type="password" autoComplete="current-password" value={f.current} onChange={set('current')} required autoFocus /></div>
          <div className="field"><label htmlFor="pw-new">Mật khẩu mới</label><input id="pw-new" className="input" type="password" autoComplete="new-password" value={f.next} onChange={set('next')} required /><span className="field-hint">Ít nhất 8 ký tự, có cả chữ và số, khác tên đăng nhập.</span></div>
          <div className="field"><label htmlFor="pw-cf">Nhập lại mật khẩu mới</label><input id="pw-cf" className="input" type="password" autoComplete="new-password" value={f.confirm} onChange={set('confirm')} required /></div>
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn">Đổi mật khẩu</button>
        </div>
      </form>
    </Modal>
  )
}

// Đổi mật khẩu và cảnh báo mật khẩu yếu
function SecuritySection() {
  const { user } = useAuth()
  const [changing, setChanging] = useState(false)
  return (
    <>
      {user.weakPassword && (
        <div className="msg msg-warning" style={{ marginBottom: 12 }}>
          Tài khoản đang dùng mật khẩu mặc định hoặc quá dễ đoán — nên đổi ngay (nhất là khi backend mở cho máy khác truy cập).
        </div>
      )}
      <Card title="Đăng nhập" desc="Bảo vệ tài khoản quản trị mạng. Sai mật khẩu 5 lần trong 1 phút thì tạm khóa đăng nhập 1 phút.">
        <Row icon="lock" label="Mật khẩu" desc="Đổi mật khẩu đăng nhập (đóng các phiên khác của bạn)" value={<span className="g-dots">••••••••</span>} onClick={() => setChanging(true)} />
      </Card>
      <ApiTokensCard />
      <Card title="Hoạt động" desc="Ai đã làm gì, lúc nào, từ phiên đăng nhập nào — lưu trên backend.">
        <Row icon="user" label="Phiên đăng nhập" desc="Các phiên đang mở và đã đóng" to="/admin/sessions" />
        <Row icon="logs" label="Nhật ký kiểm toán" desc="Đăng nhập, cấu hình intent, áp dụng, kiểm chứng, tự khắc phục" to="/admin/audit" />
      </Card>
      {changing && <PasswordModal onClose={() => setChanging(false)} />}
    </>
  )
}

// Danh sách, tạo và thu hồi API token
function ApiTokensCard() {
  const canUsers = useCan('users.manage')
  const [items, setItems] = useState(null)
  const [all, setAll] = useState(false)
  const [form, setForm] = useState(null)
  const [created, setCreated] = useState(null)
  const load = useCallback(() => listTokens(all).then((d) => setItems(d.items), (e) => toast(e.message, 'error')), [all])
  useEffect(() => {
    load()
  }, [load])
  const create = async (e) => {
    e.preventDefault()
    try {
      const r = await createToken(form.name, form.days ? Number(form.days) : null, form.readOnly)
      setCreated(r.token)
      setForm(null)
      load()
    } catch (err) {
      toast(err.message, 'error')
    }
  }
  const STATE = { active: ['badge-success', 'Còn hiệu lực'], expired: ['', 'Hết hạn'], revoked: ['badge-danger', 'Đã thu hồi'] }
  return (
    <Card
      title="API token"
      desc="Cho hệ thống khác (giám sát, CI, ITSM...) gọi API của hệ thống quản trị: gửi tiêu đề Authorization: Bearer <token>. Token mang quyền của tài khoản tạo ra nó; có thể chỉ đọc và đặt hạn dùng."
      action={<button type="button" className="btn" onClick={() => setForm({ name: '', days: 90, readOnly: true })}><Icon name="plus" size={16} /> Tạo token</button>}
    >
      {canUsers && <label className="check" style={{ padding: '0 22px 8px' }}><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Xem token của mọi tài khoản</label>}
      {items?.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Tên</th><th>Tài khoản</th><th>Quyền</th><th>Tạo lúc</th><th>Hết hạn</th><th>Dùng gần nhất</th><th>Trạng thái</th><th /></tr></thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.id}>
                  <td><b>{t.name}</b><div className="muted small mono">{t.prefix}…</div></td>
                  <td>{t.username}</td>
                  <td>{t.readOnly ? 'Chỉ đọc' : 'Như tài khoản'}</td>
                  <td className="small nowrap">{fmtTime(t.createdAt)}</td>
                  <td className="small nowrap">{t.expiresAt ? fmtTime(t.expiresAt) : 'Không hết hạn'}</td>
                  <td className="small nowrap">{t.lastUsed ? `${fmtTime(t.lastUsed)}${t.lastIp ? ` · ${t.lastIp}` : ''}` : '—'}</td>
                  <td><span className={'badge ' + STATE[t.state][0]}>{STATE[t.state][1]}</span></td>
                  <td>{t.state === 'active' && <button type="button" className="btn btn-ghost btn-sm" onClick={() => revokeToken(t.id).then(() => { toast('Đã thu hồi token'); load() }, (e) => toast(e.message, 'error'))}>Thu hồi</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="muted" style={{ padding: '0 22px 16px' }}>{items ? 'Chưa có token nào.' : 'Đang tải...'}</p>}
      {form && (
        <Modal title="Tạo API token" onClose={() => setForm(null)}>
          <form onSubmit={create}>
            <div className="modal-body">
              <div className="field"><label htmlFor="tk-name">Tên (hệ thống sẽ dùng)</label><input id="tk-name" className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required autoFocus /></div>
              <div className="field"><label htmlFor="tk-days">Hết hạn sau (ngày, bỏ trống = không hết hạn)</label><input id="tk-days" className="input" type="number" min="1" max="3650" value={form.days ?? ''} onChange={(e) => setForm({ ...form, days: e.target.value })} /></div>
              <label className="check"><input type="checkbox" checked={form.readOnly} onChange={(e) => setForm({ ...form, readOnly: e.target.checked })} /> Chỉ đọc (chỉ gọi được GET — đủ cho hệ thống giám sát)</label>
            </div>
            <div className="modal-foot">
              <button type="button" className="btn btn-ghost" onClick={() => setForm(null)}>Hủy</button>
              <button type="submit" className="btn">Tạo</button>
            </div>
          </form>
        </Modal>
      )}
      {created && (
        <Modal title="Token mới" onClose={() => setCreated(null)}>
          <div className="modal-body">
            <p>Chép token ngay — hệ thống chỉ hiện <b>một lần</b>, sau đó chỉ còn vài ký tự đầu.</p>
            <pre className="mono small" style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{created}</pre>
            <p className="field-hint">Ví dụ: curl -H &quot;Authorization: Bearer {created.slice(0, 10)}…&quot; http://&lt;IP máy ảo&gt;:8000/api/alerts/summary</p>
          </div>
          <div className="modal-foot">
            <button type="button" className="btn btn-ghost" onClick={() => navigator.clipboard?.writeText(created).then(() => toast('Đã chép token'))}><Icon name="copy" size={16} /> Chép</button>
            <button type="button" className="btn" onClick={() => setCreated(null)}>Xong</button>
          </div>
        </Modal>
      )}
    </Card>
  )
}

// Trang Bảo mật
export default function SecurityPage() {
  return (
    <SettingsPage lead="Mật khẩu, API token, phiên đăng nhập và nhật ký hoạt động">
      <SecuritySection />
    </SettingsPage>
  )
}
