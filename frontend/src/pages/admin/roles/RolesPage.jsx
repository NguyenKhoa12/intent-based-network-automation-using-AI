import { useEffect, useState } from 'react'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import RoleBadge from '../../../components/ui/RoleBadge'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { useStore } from '../../../data/store'
import { resetRolePermissions, setRolePermission, syncMatrix, syncUsers } from '../../../data/actions'
import { useAuth } from '../../../auth/useAuth'
import { useCan } from '../../../auth/useCan'
import { can, isLocked, PERMISSION_KEYS, PERMISSION_LABELS } from '../../../auth/permissions'
import { ROLES } from '../../../config/roles'
import { Card, Row, SettingsPage } from '../../../components/ui/Settings'

// Super admin (quyền users.manage) tick / bỏ tick từng ô để đổi quyền của cả vai trò.
function RolesSection() {
  const canManage = useCan('users.manage')
  const users = useStore((s) => s.users)
  const rolePermissions = useStore((s) => s.rolePermissions)
  const [resetting, setResetting] = useState(false)
  const { refresh } = useAuth()
  useEffect(() => {
    ;(canManage ? syncUsers() : syncMatrix()).catch((e) => toast(e.message, 'error'))
  }, [canManage])
  const toggle = (role, k, on) => setRolePermission(role, k, on).then(refresh, (e) => toast(e.message, 'error'))
  const state = { users, rolePermissions }
  const has = (role, k) => can(role, k, state)
  const customCount = users.filter((u) => u.permissions).length

  return (
    <>
      <Card title="Các vai trò" desc="Xếp từ quyền cao đến thấp.">
        {ROLES.map((r) => (
          <Row
            key={r.value}
            icon="shield"
            label={<RoleBadge role={r.value} />}
            value={<span className="muted">{PERMISSION_KEYS.filter((k) => has(r.value, k)).length}/{PERMISSION_KEYS.length} quyền thay đổi dữ liệu · {users.filter((u) => u.role === r.value).length} tài khoản</span>}
          />
        ))}
      </Card>
      <Card
        title="Bảng phân quyền"
        desc={
          canManage
            ? 'Tick để cấp, bỏ tick để thu quyền của cả vai trò. Mọi vai trò đều xem được mọi trang.'
            : 'Mọi vai trò đều xem được mọi trang. Chỉ Super Admin chỉnh được bảng này.'
        }
      >
        <p className="muted small" style={{ padding: '0 22px' }}>Bảng lưu trên backend và được áp dụng ngay cho mọi thao tác (API kiểm tra quyền mỗi request), kể cả API token.</p>
        <div className="table-wrap">
          <table className="table g-matrix">
            <thead><tr><th>Quyền</th>{ROLES.map((r) => <th key={r.value}>{r.label}</th>)}</tr></thead>
            <tbody>
              {Object.entries(PERMISSION_LABELS).map(([k, label]) => (
                <tr key={k}>
                  <td>{label}</td>
                  {ROLES.map((r) => {
                    const on = has(r.value, k)
                    const locked = isLocked(r.value, k)
                    return (
                      <td key={r.value}>
                        {canManage ? (
                          <input
                            type="checkbox"
                            className="g-tick"
                            checked={on}
                            disabled={locked}
                            title={locked ? 'Super Admin luôn giữ quyền này để không ai bị khóa ngoài trang phân quyền' : undefined}
                            aria-label={`${r.label}: ${label}`}
                            onChange={(e) => toggle(r.value, k, e.target.checked)}
                          />
                        ) : on ? (
                          <span className="g-yes" aria-label="Có"><Icon name="check" size={14} /></span>
                        ) : (
                          <span className="muted" aria-label="Không">—</span>
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="g-matrix-foot">
          <span className="muted small">
            {rolePermissions ? 'Đang dùng bảng đã chỉnh.' : 'Đang dùng bảng mặc định.'}
            {customCount > 0 && ` ${customCount} tài khoản có quyền riêng, không theo bảng này.`}
          </span>
          {canManage && (
            <button type="button" className="btn btn-ghost btn-sm" disabled={!rolePermissions} onClick={() => setResetting(true)}>
              <Icon name="refresh" size={14} /> Khôi phục mặc định
            </button>
          )}
        </div>
      </Card>
      {resetting && (
        <ConfirmModal
          title="Khôi phục bảng phân quyền"
          message="Đưa bảng phân quyền theo vai trò về mặc định? Quyền riêng của từng tài khoản giữ nguyên."
          confirmLabel="Khôi phục"
          danger={false}
          onConfirm={() => resetRolePermissions().then(() => { refresh(); toast('Đã khôi phục bảng phân quyền mặc định') }, (e) => toast(e.message, 'error'))}
          onClose={() => setResetting(false)}
        />
      )}
    </>
  )
}

// Trang Phân quyền
export default function RolesPage() {
  return (
    <SettingsPage lead="Tick để chọn vai trò nào được làm gì; quyền riêng từng tài khoản đặt ở Người dùng & nhật ký › Người dùng">
      <RolesSection />
    </SettingsPage>
  )
}
