import Icon from '../components/ui/Icon'
import { useScope } from '../data/scope'
import { byCountry, siteShort } from '../utils/sites'
import '../styles/sites.css'

// Chọn phạm vi đang xem ở thanh trên
export default function ScopePicker() {
  const scope = useScope()
  const sites = scope.data?.sites ?? []
  if (!sites.length && !scope.allowed) return null
  if (scope.locked) {
    return (
      <span className="scope-pick locked" title="Tài khoản của bạn chỉ quản lý chi nhánh này">
        <Icon name="building" size={16} />
        <span className="scope-name">{scope.label}</span>
        <Icon name="lock" size={14} />
      </span>
    )
  }
  const groups = byCountry(sites)
  return (
    <label className="scope-pick" title="Phạm vi đang xem: các trang lọc theo chi nhánh này">
      <Icon name="building" size={16} />
      <select className="scope-select" aria-label="Phạm vi đang xem" value={scope.code} onChange={(e) => scope.setScope(e.target.value)}>
        <option value="">{scope.allowed ? (scope.allowed.length > (scope.managed?.length ?? 0) ? 'Các chi nhánh được xem' : 'Các chi nhánh của tôi') : 'Toàn doanh nghiệp'}</option>
        {groups.map((g) => (
          <optgroup key={g.key} label={g.label}>
            {g.rows.map((s) => <option key={s.code} value={s.code}>{siteShort(s)}{scope.canManage(s.code) ? '' : ' (chỉ xem)'}</option>)}
          </optgroup>
        ))}
      </select>
    </label>
  )
}
