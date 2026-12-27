import { useState } from 'react'
import Modal from '../../../components/ui/Modal'
import Avatar from '../../../components/ui/Avatar'
import { ROLES } from '../../../config/roles'
import { saveUser, syncUsers } from '../../../data/actions'
import { setAvatarVersion } from '../../../data/avatars'
import { useSites } from '../../../api/sites'
import { removeUserAvatar } from '../../../api/nms'
import { useAuth } from '../../../auth/useAuth'
import { toast } from '../../../components/ui/toast'

// Tạo / sửa người dùng — lưu trên backend
export default function UserModal({ user, users, onClose }) {
  const isNew = !user
  const [f, setF] = useState(user ? { ...user, email: user.email ?? '', sites: user.sites ?? [] } : { username: '', fullName: '', email: '', password: '', role: 'viewer', status: 'active', sites: [] })
  const siteData = useSites()
  const allSites = siteData?.sites ?? []
  const [limited, setLimited] = useState((user?.sites ?? []).length > 0)
  const toggleSite = (code) => setF({ ...f, sites: f.sites.includes(code) ? f.sites.filter((c) => c !== code) : [...f.sites, code] })
  const initView = user?.viewSites
  const [viewMode, setViewMode] = useState(initView === '*' ? 'all' : Array.isArray(initView) && initView.length ? 'some' : 'none')
  const [viewSites, setViewSites] = useState(Array.isArray(initView) ? initView : [])
  const toggleView = (code) => setViewSites(viewSites.includes(code) ? viewSites.filter((c) => c !== code) : [...viewSites, code])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { user: me } = useAuth()
  const [avatar, setAvatar] = useState(user?.avatar ?? null)
  const [removing, setRemoving] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  const dropAvatar = async () => {
    setBusy(true)
    try {
      await removeUserAvatar(user.username)
      setAvatarVersion(user.username, null)
      setAvatar(null)
      toast(`Đã xóa ảnh đại diện của ${user.username}`)
      syncUsers().catch(() => {})
    } catch (err) {
      setError(err.message)
    }
    setRemoving(false)
    setBusy(false)
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    const username = f.username.trim()
    if (!/^[a-zA-Z0-9._-]{3,32}$/.test(username)) return setError('Tên đăng nhập 3–32 ký tự, chỉ gồm chữ không dấu, số, dấu . _ -')
    if (users.some((u) => u.username.toLowerCase() === username.toLowerCase() && u.id !== user?.id)) return setError('Tên đăng nhập đã tồn tại.')
    if (isNew && f.password.length < 8) return setError('Mật khẩu cần ít nhất 8 ký tự.')
    const sites = f.role !== 'super_admin' && limited ? f.sites : []
    if (f.role !== 'super_admin' && limited && !sites.length) return setError('Chọn ít nhất một chi nhánh, hoặc chọn Toàn doanh nghiệp.')
    const extraView = viewSites.filter((c) => !sites.includes(c))
    if (sites.length && viewMode === 'some' && !extraView.length) return setError('Chọn ít nhất một chi nhánh được xem thêm, hoặc chọn "Chỉ chi nhánh quản lý".')
    const view = !sites.length ? [] : viewMode === 'all' ? '*' : viewMode === 'some' ? extraView : []
    setBusy(true)
    try {
      await saveUser({ ...f, sites, viewSites: view, username, fullName: f.fullName.trim() || username, email: f.email.trim() })
      toast(isNew ? 'Đã tạo người dùng' : 'Đã lưu người dùng')
      onClose()
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }

  return (
    <Modal title={isNew ? 'Thêm người dùng' : `Sửa ${user.username}`} onClose={onClose}>
      <form onSubmit={handleSubmit}>
        <div className="modal-body">
          <div className="field">
            <label htmlFor="u-username">Tên đăng nhập</label>
            <input id="u-username" className="input" autoComplete="off" value={f.username} onChange={set('username')} required autoFocus disabled={!isNew} />
          </div>
          <div className="field">
            <label htmlFor="u-fullname">Họ tên</label>
            <input id="u-fullname" className="input" value={f.fullName} onChange={set('fullName')} />
          </div>
          <div className="field">
            <label htmlFor="u-email">Email</label>
            <input id="u-email" className="input" type="email" value={f.email} onChange={set('email')} />
            <span className="field-hint">Nhận thông báo khi được giao xử lý cảnh báo (kênh email bật "gửi cho người được giao").</span>
          </div>
          {!isNew && avatar && user.username !== me?.username && (
            <fieldset className="field">
              <legend className="field-label">Ảnh đại diện</legend>
              <div className="user-chip">
                <Avatar username={user.username} version={avatar} size="md" />
                {removing ? (
                  <>
                    <button type="button" className="btn btn-danger btn-sm" disabled={busy} onClick={dropAvatar}>Xác nhận xóa ảnh</button>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => setRemoving(false)}>Thôi</button>
                  </>
                ) : (
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => setRemoving(true)}>Xóa ảnh</button>
                )}
              </div>
              <span className="field-hint">Chỉ gỡ được ảnh không phù hợp, không đặt ảnh thay; {user.username} tự đổi ảnh ở Tài khoản › Thông tin cá nhân.</span>
            </fieldset>
          )}
          {isNew && (
            <div className="field">
              <label htmlFor="u-password">Mật khẩu</label>
              <input id="u-password" className="input" type="password" autoComplete="new-password" value={f.password} onChange={set('password')} required />
              <span className="field-hint">Ít nhất 8 ký tự, có cả chữ và số, khác tên đăng nhập.</span>
            </div>
          )}
          <div className="field">
            <label htmlFor="u-role">Vai trò</label>
            <select id="u-role" className="input" value={f.role} onChange={set('role')}>
              {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
            </select>
          </div>
          <fieldset className="field">
            <legend className="field-label">Chi nhánh quản lý</legend>
            {f.role === 'super_admin' ? (
              <span className="field-hint">Super Admin luôn quản lý toàn doanh nghiệp.</span>
            ) : (
              <>
                <label className="check-label"><input type="radio" name="u-scope" checked={!limited} onChange={() => setLimited(false)} /> Toàn doanh nghiệp</label>
                <label className="check-label"><input type="radio" name="u-scope" checked={limited} onChange={() => setLimited(true)} /> Chỉ các chi nhánh:</label>
                {limited && (
                  <div className="check-row" style={{ flexWrap: 'wrap', gap: '4px 16px', marginLeft: 24 }}>
                    {allSites.map((s) => (
                      <label key={s.code} className="check-label">
                        <input type="checkbox" checked={f.sites.includes(s.code)} onChange={() => toggleSite(s.code)} /> {s.code} · {s.city || s.name}
                      </label>
                    ))}
                    {!allSites.length && <span className="muted small">Chưa đọc được danh sách chi nhánh</span>}
                  </div>
                )}
                <span className="field-hint">
                  Tài khoản giới hạn chi nhánh chỉ thấy và chỉ sửa được intent, liên kết, cảnh báo, yêu cầu duyệt của các chi nhánh đó; thao tác của cả mạng
                  (chạy / dừng mạng, áp dụng lại mọi intent) và quyền cài đặt hệ thống, quản lý người dùng, xóa log luôn bị bỏ.
                </span>
              </>
            )}
          </fieldset>
          {f.role !== 'super_admin' && limited && (
            <fieldset className="field">
              <legend className="field-label">Quyền xem sơ đồ</legend>
              <label className="check-label"><input type="radio" name="u-view" checked={viewMode === 'none'} onChange={() => setViewMode('none')} /> Chỉ chi nhánh quản lý</label>
              <label className="check-label"><input type="radio" name="u-view" checked={viewMode === 'some'} onChange={() => setViewMode('some')} /> Xem thêm các chi nhánh:</label>
              {viewMode === 'some' && (
                <div className="check-row" style={{ flexWrap: 'wrap', gap: '4px 16px', marginLeft: 24 }}>
                  {allSites.filter((s) => !f.sites.includes(s.code)).map((s) => (
                    <label key={s.code} className="check-label">
                      <input type="checkbox" checked={viewSites.includes(s.code)} onChange={() => toggleView(s.code)} /> {s.code} · {s.city || s.name}
                    </label>
                  ))}
                  {!allSites.length && <span className="muted small">Chưa đọc được danh sách chi nhánh</span>}
                </div>
              )}
              <label className="check-label"><input type="radio" name="u-view" checked={viewMode === 'all'} onChange={() => setViewMode('all')} /> Xem toàn bộ sơ đồ doanh nghiệp</label>
              <span className="field-hint">
                Chi nhánh được xem thêm chỉ để xem (sơ đồ, thiết bị, trạng thái); tạo / sửa intent, bật / tắt liên kết, xử lý cảnh báo vẫn chỉ trong chi nhánh quản lý.
              </span>
            </fieldset>
          )}
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn" disabled={busy}>{isNew ? 'Tạo người dùng' : 'Lưu'}</button>
        </div>
      </form>
    </Modal>
  )
}
