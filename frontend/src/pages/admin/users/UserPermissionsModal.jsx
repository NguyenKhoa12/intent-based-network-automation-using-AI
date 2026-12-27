import { useEffect, useRef, useState } from 'react'
import Modal from '../../../components/ui/Modal'
import RoleBadge from '../../../components/ui/RoleBadge'
import { toast } from '../../../components/ui/toast'
import { effectivePermissions, isLocked, PERMISSION_LABELS, rolePermissions } from '../../../auth/permissions'
import { setUserPermissions } from '../../../data/actions'
import { useAuth } from '../../../auth/useAuth'

// Ô tick ba trạng thái: true, false, 'mixed' (các tài khoản đang chọn có quyền khác nhau)
function TriCheck({ value, disabled, onChange, label }) {
  const ref = useRef(null)
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = value === 'mixed'
  }, [value])
  return (
    <label className={'perm-check' + (disabled ? ' disabled' : '')}>
      <input ref={ref} type="checkbox" checked={value === true} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
    </label>
  )
}

// Đặt quyền cho một hoặc nhiều tài khoản: theo vai trò, hoặc quyền riêng tick từng ô.
export default function UserPermissionsModal({ users, onSaved, onClose }) {
  const [mode, setMode] = useState(users.some((u) => u.permissions) ? 'custom' : 'role')
  const [changes, setChanges] = useState({})

  const allSuper = users.every((u) => u.role === 'super_admin')
  const valueOf = (k) => {
    if (k in changes) return changes[k]
    const count = users.filter((u) => effectivePermissions(u).includes(k)).length
    return count === users.length ? true : count === 0 ? false : 'mixed'
  }
  const roleValueOf = (k) => {
    const count = users.filter((u) => rolePermissions(u.role).includes(k)).length
    return count === users.length ? true : count === 0 ? false : 'mixed'
  }

  const { refresh } = useAuth()
  const save = async () => {
    try {
      await setUserPermissions(users.map((u) => u.id), mode === 'role' ? null : changes)
      refresh()
      onSaved?.()
      toast(users.length > 1 ? `Đã lưu quyền cho ${users.length} tài khoản` : `Đã lưu quyền cho ${users[0].username}`)
      onClose()
    } catch (e) {
      toast(e.message, 'error')
    }
  }

  const title = users.length > 1 ? `Phân quyền ${users.length} tài khoản` : `Phân quyền ${users[0].username}`
  return (
    <Modal title={title} onClose={onClose}>
      <div className="modal-body">
        <div className="perm-users">
          {users.map((u) => (
            <span key={u.id} className="perm-user"><b>{u.username}</b> <RoleBadge role={u.role} /></span>
          ))}
        </div>

        <div className="perm-mode" role="radiogroup" aria-label="Cách cấp quyền">
          <label><input type="radio" name="perm-mode" checked={mode === 'role'} onChange={() => setMode('role')} /> Theo vai trò</label>
          <label><input type="radio" name="perm-mode" checked={mode === 'custom'} onChange={() => setMode('custom')} /> Quyền riêng</label>
        </div>
        <p className="field-hint">
          {mode === 'role'
            ? 'Quyền lấy từ bảng phân quyền theo vai trò; đổi bảng thì các tài khoản này đổi theo.'
            : users.length > 1
              ? 'Ô có dấu − là quyền khác nhau giữa các tài khoản; không bấm vào thì giữ nguyên quyền của từng người.'
              : 'Tick các quyền tài khoản này được làm, không phụ thuộc bảng vai trò.'}
        </p>

        <div className="perm-list">
          {Object.entries(PERMISSION_LABELS).map(([k, label]) => {
            const locked = users.some((u) => isLocked(u.role, k))
            return (
              <TriCheck
                key={k}
                label={label + (locked ? (allSuper ? ' (Super Admin luôn có)' : ' (Super Admin luôn giữ)') : '')}
                value={mode === 'role' ? roleValueOf(k) : allSuper && locked ? true : valueOf(k)}
                disabled={mode === 'role' || (allSuper && locked)}
                onChange={(on) => setChanges({ ...changes, [k]: on })}
              />
            )
          })}
        </div>
        <p className="notice">Lưu tạm trên trình duyệt; backend chưa áp dụng quyền riêng (vẫn kiểm tra theo vai trò).</p>
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
        <button type="button" className="btn" onClick={save}>Lưu</button>
      </div>
    </Modal>
  )
}
