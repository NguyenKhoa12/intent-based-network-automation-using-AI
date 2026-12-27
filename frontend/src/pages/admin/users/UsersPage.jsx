import { useEffect, useState } from 'react'
import TablePage from '../../../components/ui/TablePage'
import UserModal from './UserModal'
import UserPermissionsModal from './UserPermissionsModal'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Modal from '../../../components/ui/Modal'
import RoleBadge from '../../../components/ui/RoleBadge'
import Avatar from '../../../components/ui/Avatar'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { useStore } from '../../../data/store'
import { deleteUser, setUserPassword, setUserStatus, syncUsers } from '../../../data/actions'
import { useAuth } from '../../../auth/useAuth'
import { useCan } from '../../../auth/useCan'
import { ROLES } from '../../../config/roles'
import { fmtTime } from '../../../utils/format'
import { SettingsPage } from '../../../components/ui/Settings'

// Hộp đặt lại mật khẩu
function ResetPasswordModal({ user, onClose }) {
  const [pw, setPw] = useState('')
  const [error, setError] = useState('')
  const submit = async (e) => {
    e.preventDefault()
    try {
      await setUserPassword(user.username, pw)
      toast(`Đã đặt lại mật khẩu cho ${user.username} (đã đóng các phiên đang mở của tài khoản này)`)
      onClose()
    } catch (err) {
      setError(err.message)
    }
  }
  return (
    <Modal title={`Đặt lại mật khẩu ${user.username}`} onClose={onClose}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <div className="field">
            <label htmlFor="rp-pw">Mật khẩu mới</label>
            <input id="rp-pw" className="input" type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} required autoFocus />
            <span className="field-hint">Ít nhất 8 ký tự, có cả chữ và số. Báo mật khẩu cho người dùng qua kênh an toàn và nhắc họ đổi lại.</span>
          </div>
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn">Đặt lại</button>
        </div>
      </form>
    </Modal>
  )
}

// Danh sách người dùng
function UsersSection() {
  const users = useStore((s) => s.users)
  const { user: me } = useAuth()
  const canManage = useCan('users.manage')
  const [role, setRole] = useState('')
  const [editing, setEditing] = useState(null)
  const [confirm, setConfirm] = useState(null)
  const [resetting, setResetting] = useState(null)
  const [selected, setSelected] = useState([])
  const [permUsers, setPermUsers] = useState(null)
  const [loadError, setLoadError] = useState('')
  useEffect(() => {
    if (canManage) syncUsers().then(() => setLoadError(''), (e) => setLoadError(e.message))
  }, [canManage])
  const act = (p, msg) => p.then(() => toast(msg), (e) => toast(e.message, 'error'))

  const superAdmins = users.filter((u) => u.role === 'super_admin' && u.status === 'active').length
  const protectedUser = (u) => u.username === me.username || (u.role === 'super_admin' && superAdmins <= 1)

  const shown = users.filter((u) => !role || u.role === role)
  const picked = users.filter((u) => selected.includes(u.id))
  const allPicked = shown.length > 0 && shown.every((u) => selected.includes(u.id))
  const toggle = (id) => setSelected(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id])
  const toggleAll = () =>
    setSelected(allPicked ? selected.filter((id) => !shown.some((u) => u.id === id)) : [...new Set([...selected, ...shown.map((u) => u.id)])])

  const rows = shown
    .map((u) => [
      ...(canManage ? [<input key="sel" type="checkbox" aria-label={`Chọn ${u.username}`} checked={selected.includes(u.id)} onChange={() => toggle(u.id)} />] : []),
      <div key="n" className="g-user">
        <Avatar username={u.username} version={u.avatar ?? null} />
        <div><b>{u.username}</b>{u.username === me.username && <span className="muted small"> (bạn)</span>}<div className="muted small">{u.fullName}</div></div>
      </div>,
      <span key="r" className="g-role-cell">
        <RoleBadge role={u.role} />
        {u.permissions && <span className="badge badge-warning" title="Tài khoản có quyền riêng, không theo vai trò">Quyền riêng</span>}
      </span>,
      <span key="si" className="small">
        {u.sites?.length ? u.sites.join(', ') : <span className="muted">Toàn doanh nghiệp</span>}
        {u.sites?.length > 0 && u.viewSites && <span className="muted"> · xem thêm {u.viewSites === '*' ? 'toàn bộ' : u.viewSites.join(', ')}</span>}
      </span>,
      u.status === 'active' ? <span key="s" className="badge badge-success">Hoạt động</span> : <span key="s" className="badge badge-danger">Đã khóa</span>,
      <span key="c" className="small nowrap">{u.lastLogin ? fmtTime(u.lastLogin) : <span className="muted">Chưa đăng nhập</span>}</span>,
      canManage ? (
        <div key="a" className="row-actions">
          <button type="button" className="icon-btn" title="Sửa" aria-label="Sửa" onClick={() => setEditing(u)}><Icon name="edit" size={16} /></button>
          <button type="button" className="icon-btn" title="Phân quyền" aria-label={`Phân quyền ${u.username}`} onClick={() => setPermUsers([u])}><Icon name="key" size={16} /></button>
          <button type="button" className="icon-btn" title="Đặt lại mật khẩu" aria-label={`Đặt lại mật khẩu ${u.username}`} onClick={() => setResetting(u)}><Icon name="lock" size={16} /></button>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            disabled={protectedUser(u)}
            onClick={() => act(setUserStatus(u.id, u.status === 'active' ? 'locked' : 'active'), u.status === 'active' ? 'Đã khóa tài khoản (phiên đang mở bị đóng)' : 'Đã mở khóa')}
          >
            {u.status === 'active' ? 'Khóa' : 'Mở khóa'}
          </button>
          <button type="button" className="icon-btn danger" title="Xóa" aria-label="Xóa" disabled={protectedUser(u)} onClick={() => setConfirm(u)}><Icon name="trash" size={16} /></button>
        </div>
      ) : (
        ''
      ),
    ])

  return (
    <>
      <TablePage
        bare
        top={!canManage && <div className="msg msg-warning" style={{ marginBottom: 12 }}>Chỉ người có quyền quản lý người dùng xem được danh sách tài khoản.</div>}
        columns={[
          ...(canManage ? [<input key="all" type="checkbox" aria-label="Chọn tất cả" checked={allPicked} onChange={toggleAll} />] : []),
          'Người dùng', 'Vai trò', 'Chi nhánh', 'Trạng thái', 'Đăng nhập gần nhất', '',
        ]}
        rows={rows}
        filters={
          <select className="input" aria-label="Lọc vai trò" value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="">Mọi vai trò</option>
            {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </select>
        }
        extraActions={
          canManage && (
            <button type="button" className="btn btn-ghost" disabled={picked.length === 0} onClick={() => setPermUsers(picked)}>
              <Icon name="key" size={16} /> Phân quyền{picked.length > 0 ? ` (${picked.length})` : ''}
            </button>
          )
        }
        actionLabel={canManage ? 'Thêm người dùng' : undefined}
        onAction={() => setEditing({})}
        emptyTitle={loadError || (canManage ? 'Đang tải...' : 'Không có quyền xem')}
        note={canManage && <p>Tài khoản lưu trên backend; khóa / xóa tài khoản thì các phiên đang mở của tài khoản đó bị đóng ngay. Luôn còn ít nhất một Super Admin đang hoạt động; không tự khóa / xóa / hạ quyền chính mình.</p>}
      />
      {permUsers && <UserPermissionsModal users={permUsers} onSaved={() => setSelected([])} onClose={() => setPermUsers(null)} />}
      {editing && <UserModal user={editing.id ? editing : null} users={users} onClose={() => setEditing(null)} />}
      {resetting && <ResetPasswordModal user={resetting} onClose={() => setResetting(null)} />}
      {confirm && (
        <ConfirmModal title="Xóa người dùng" message={`Xóa tài khoản ${confirm.username}? Phiên đang mở và API token của tài khoản này bị thu hồi; nhật ký cũ vẫn giữ tên.`} onConfirm={() => act(deleteUser(confirm.id), 'Đã xóa người dùng')} onClose={() => setConfirm(null)} />
      )}
    </>
  )
}

// Trang Người dùng
export default function UsersPage() {
  return (
    <SettingsPage lead="Thêm, sửa, khóa tài khoản, gán vai trò và chi nhánh được quản lý">
      <UsersSection />
    </SettingsPage>
  )
}
