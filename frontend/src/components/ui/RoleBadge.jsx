import { getRole } from '../../config/roles'

// Nhãn vai trò tài khoản
export default function RoleBadge({ role }) {
  const info = getRole(role)
  return <span className={'badge ' + (info?.badge ?? '')}>{info?.label ?? role}</span>
}
