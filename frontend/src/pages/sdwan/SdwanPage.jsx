import { Link, Navigate, useParams } from 'react-router-dom'
import EmptyState from '../../components/ui/EmptyState'
import { useIntents } from '../../api/intents'
import { useSdwan } from '../../api/sdwan'
import { useCan } from '../../auth/useCan'
import { useScope } from '../../data/scope'
import SdwanAi from './analytics/SdwanAi'
import SdwanEvents from './events/SdwanEvents'
import SdwanIpsec from './ipsec/SdwanIpsec'
import SdwanLinks from './links/SdwanLinks'
import SdwanOverview from './overview/SdwanOverview'
import SdwanPolicies from './policies/SdwanPolicies'
import SdwanQos from './qos/SdwanQos'

const VIEWS = { overview: 'overview', links: 'links', policies: 'policies', events: 'events', analytics: 'ml', ipsec: 'ipsec', qos: 'qos' }

// Khung chung của nhóm SD-WAN: tải dữ liệu một lần, lọc theo phạm vi chi nhánh, hiện chức năng theo /sdwan/:view
export default function SdwanPage() {
  const [data, reload] = useSdwan()
  const key = data?.sdwan ? data.network_key : ''
  const intentsData = useIntents(key)
  const canWrite = useCan('config.write')
  const canControl = useCan('network.control')
  const { view } = useParams()
  const tab = VIEWS[view]
  const scope = useScope()

  if (!tab) return <Navigate to="/sdwan/overview" replace />
  if (!data) return <div className="page"><div className="card"><EmptyState title="Đang tải..." /></div></div>
  if (!data.sdwan) {
    return (
      <div className="page">
        <div className="card">
          <div className="card-body">
            <EmptyState title="Mạng đang chạy không có SD-WAN" hint={data.error || data.reason} />
            <p className="small muted" style={{ textAlign: 'center' }}>
              SD-WAN có ở mạng doanh nghiệp ( trụ sở HQ + 5 chi nhánh CN1–CN5, đường MPLS / Internet / LTE): netlab-agent cần dựng mạng này (tham số <span className="mono">--network enterprise6:enterprise6</span> trong netlab-agent.service).
            </p>
            <div style={{ textAlign: 'center' }}>
              <Link className="btn" to="/system/lab">Xem Mạng mô phỏng</Link>
            </div>
          </div>
        </div>
      </div>
    )
  }

  const linkIn = (id) => !scope.codes || !id || (id.includes('~') ? id.split('~') : [id, data.hub]).some((c) => scope.codes.has(c))
  const policies = (intentsData?.network_key === key ? intentsData.intents : [])
    .filter((i) => i.type === 'sdwan')
    .filter((i) => !scope.codes || !i.sites || i.sites.some((c) => scope.codes.has(c)))
  const sitesIn = data.sites.filter((s) => scope.inScope(s.site))
  const allLinks = sitesIn.flatMap((s) => s.links.map((l) => ({ ...l, site: s.site, hub: s.hub })))
  const routerSite = Object.fromEntries(data.sites.flatMap((s) => [[s.router, s.site], ...(s.backup ? [[s.backup, s.site]] : [])]))

  return (
    <div className="page">
      {data.alert && <div className="msg msg-error" style={{ marginBottom: 16 }}>{data.alert}</div>}
      {tab === 'overview' && <SdwanOverview data={data} scope={scope} policies={policies} sitesIn={sitesIn} allLinks={allLinks} linkIn={linkIn} />}
      {tab === 'links' && <SdwanLinks data={data} reload={reload} allLinks={allLinks} linkIn={linkIn} canControl={canControl} />}
      {tab === 'policies' && <SdwanPolicies data={data} networkKey={key} policies={policies} canWrite={canWrite} />}
      {tab === 'events' && <SdwanEvents data={data} linkIn={linkIn} />}
      {tab === 'ml' && <SdwanAi ml={data.ml} />}
      {tab === 'ipsec' && <SdwanIpsec canControl={canControl} siteIn={scope.inScope} />}
      {tab === 'qos' && <SdwanQos routerIn={(r) => scope.inScope(routerSite[r])} />}
    </div>
  )
}
