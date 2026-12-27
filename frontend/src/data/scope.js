import { useAuth } from '../auth/useAuth'
import { useSites } from '../api/sites'
import { siteShort } from '../utils/sites'
import { setState, useStore } from './store'

// Đổi phạm vi đang xem (toàn doanh nghiệp / một chi nhánh)
export function setScope(code) {
  setState((s) => ({ ...s, scope: code || '' }))
}

// Phạm vi đang xem và các hàm lọc theo chi nhánh
export function useScope() {
  const { user } = useAuth()
  const stored = useStore((s) => s.scope ?? '')
  const data = useSites()
  const managed = Array.isArray(user?.sites) && user.sites.length ? user.sites : null
  const extra = user?.viewSites
  const allowed = !managed || extra === '*' ? null : [...new Set([...managed, ...(Array.isArray(extra) ? extra : [])])]
  const canManage = (c) => !managed || managed.includes(c)
  const known = data?.sites?.length ? data.sites.map((s) => s.code) : null
  let code = stored
  if (code && allowed && !allowed.includes(code)) code = ''
  if (code && known && !known.includes(code)) code = ''
  if (!code && allowed?.length === 1) code = allowed[0]
  const codes = code ? new Set([code]) : allowed ? new Set(allowed) : null
  const nodeSites = data?.node_sites ?? {}
  const site = code ? data?.sites?.find((s) => s.code === code) ?? null : null
  return {
    code,
    codes,
    allowed,
    managed,
    canManage,
    readOnly: !!code && !canManage(code),
    locked: allowed?.length === 1,
    site,
    data,
    nodeSites,
    inScope: (c) => !codes || codes.has(c),
    nodeIn: (id) => !codes || codes.has(nodeSites[id]),
    label: code ? (site ? siteShort(site) : code) : allowed ? (allowed.length > (managed?.length ?? 0) ? 'Các chi nhánh được xem' : 'Các chi nhánh của tôi') : 'Toàn doanh nghiệp',
    setScope,
  }
}
