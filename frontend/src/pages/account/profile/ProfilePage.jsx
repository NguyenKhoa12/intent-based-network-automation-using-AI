import { useRef, useState } from 'react'
import Avatar from '../../../components/ui/Avatar'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Modal from '../../../components/ui/Modal'
import RoleBadge from '../../../components/ui/RoleBadge'
import { toast } from '../../../components/ui/toast'
import { useStore } from '../../../data/store'
import { setAvatarVersion } from '../../../data/avatars'
import { removeMyAvatar, updateMe, uploadAvatar } from '../../../api/nms'
import { useAuth } from '../../../auth/useAuth'
import { effectivePermissions, PERMISSION_LABELS } from '../../../auth/permissions'
import { fmtTime } from '../../../utils/format'
import { prepareImage } from '../../../utils/image'
import { Card, Row, SettingsPage } from '../../../components/ui/Settings'

const AVATAR = { mode: 'crop', size: 256, gifMax: 2 * 1024 * 1024 }

// Dòng ảnh đại diện: xem trước, chọn ảnh mới (GIF hoặc ảnh thường), xóa ảnh
function AvatarRow() {
  const { user, refresh } = useAuth()
  const input = useRef(null)
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const run = async (fn, msg) => {
    setBusy(true)
    try {
      const me = await fn()
      setAvatarVersion(me.username, me.avatar)
      await refresh()
      toast(msg)
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }
  const pick = (e) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (file) run(async () => uploadAvatar(await prepareImage(file, AVATAR)), 'Đã đổi ảnh đại diện')
  }
  return (
    <>
      <Row
        icon="image"
        label="Ảnh đại diện"
        desc="GIF giữ nguyên chuyển động (tối đa 2 MB); PNG, JPG, WebP được cắt vuông 256 × 256"
        value={<Avatar username={user.username} version={user.avatar ?? null} size="lg" />}
        end={
          <>
            <input ref={input} type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden onChange={pick} />
            <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => input.current?.click()}>
              {busy ? 'Đang lưu...' : user.avatar ? 'Đổi ảnh' : 'Chọn ảnh'}
            </button>
            {user.avatar && (
              <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => setConfirm(true)}>Xóa</button>
            )}
          </>
        }
      />
      {confirm && (
        <ConfirmModal
          title="Xóa ảnh đại diện"
          message="Xóa ảnh đại diện? Tài khoản sẽ hiện chữ cái đầu của họ tên."
          onConfirm={() => run(removeMyAvatar, 'Đã xóa ảnh đại diện')}
          onClose={() => setConfirm(false)}
        />
      )}
    </>
  )
}

// Hộp sửa họ tên và email
function ProfileModal({ onClose }) {
  const { user, refresh } = useAuth()
  const [f, setF] = useState({ fullName: user.fullName ?? '', email: user.email ?? '' })
  const [error, setError] = useState('')
  const submit = async (e) => {
    e.preventDefault()
    try {
      await updateMe(f)
      await refresh()
      toast('Đã lưu thông tin cá nhân')
      onClose()
    } catch (err) {
      setError(err.message)
    }
  }
  return (
    <Modal title="Sửa thông tin cá nhân" onClose={onClose}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <div className="field"><label htmlFor="pf-name">Họ tên</label><input id="pf-name" className="input" value={f.fullName} onChange={(e) => setF({ ...f, fullName: e.target.value })} autoFocus /></div>
          <div className="field">
            <label htmlFor="pf-email">Email</label>
            <input id="pf-email" className="input" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} />
            <span className="field-hint">Nhận thông báo khi được giao xử lý cảnh báo (nếu có kênh email).</span>
          </div>
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn">Lưu</button>
        </div>
      </form>
    </Modal>
  )
}

// Thông tin tài khoản, vai trò, quyền
function AccountSection() {
  const { user } = useAuth()
  const users = useStore((s) => s.users)
  const rolePermissions = useStore((s) => s.rolePermissions)
  const [editing, setEditing] = useState(false)
  const mine = effectivePermissions(user, { users, rolePermissions })
  return (
    <>
      <Card title="Thông tin cơ bản" desc="Tài khoản đang đăng nhập (lưu trên backend).">
        <AvatarRow />
        <Row icon="user" label="Họ tên" value={user.fullName} onClick={() => setEditing(true)} />
        <Row icon="idcard" label="Tên đăng nhập" value={<span className="mono">{user.username}</span>} />
        <Row icon="bell" label="Email" desc="Nhận thông báo cảnh báo được giao" value={user.email || <span className="muted">Chưa có</span>} onClick={() => setEditing(true)} />
        <Row icon="shield" label="Vai trò" value={<RoleBadge role={user.role} />} />
        {user.lastLogin && <Row icon="lock" label="Đăng nhập gần nhất" value={fmtTime(user.lastLogin)} />}
      </Card>
      {editing && <ProfileModal onClose={() => setEditing(false)} />}
      <Card title="Quyền của bạn" desc="Theo vai trò hoặc quyền riêng super admin đặt cho tài khoản. Backend kiểm tra lại mỗi lần thao tác.">
        {Object.entries(PERMISSION_LABELS).map(([k, label]) => {
          const ok = mine.includes(k)
          return (
            <Row
              key={k}
              icon={ok ? 'check' : 'x'}
              tone={ok ? 'ok' : 'off'}
              label={label}
              end={<span className={'badge ' + (ok ? 'badge-success' : '')}>{ok ? 'Được phép' : 'Không'}</span>}
            />
          )
        })}
      </Card>
    </>
  )
}

// Trang Thông tin tài khoản
export default function ProfilePage() {
  return (
    <SettingsPage lead="Ảnh đại diện, họ tên, tên đăng nhập, vai trò và quyền của bạn">
      <AccountSection />
    </SettingsPage>
  )
}
