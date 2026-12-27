import { useMemo, useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import NetworkGate, { LabLink } from '../../../components/network/NetworkGate'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import { netLink } from '../../../config/site'
import { day0SegColor, vlanColorMap } from '../../../config/vlanColors'
import { day0Segments, day0Sites } from '../../../utils/day0'
import { useNetworkView } from '../../../data/useNetworkView'
import { useTheme } from '../../../theme/theme'
import { controllerKinds, deviceNames, offlineNodes, withControllers } from '../../../utils/devices'
import { graphInScope } from '../../../utils/sites'
import { useSdwan } from '../../../api/sdwan'
import { useTelemetry } from '../../../data/useTelemetry'
import TelemetryBadge from '../../../components/network/TelemetryBadge'
import Diagram from './Diagram'
import { setFlowOn, useFlowEffect } from './flowEffect'

// Khóa liên kết không phụ thuộc chiều
const pairKey = (a, b) => [a, b].sort().join('|')

// Gắn số đo SLA gần nhất (độ trễ khứ hồi về trụ sở) vào dây router biên – nhà mạng WAN của từng chi nhánh
function withWanRtt(data, sdwan) {
  if (!data || !sdwan?.sites) return data
  const m = new Map()
  for (const s of sdwan.sites) {
    for (const l of s.links ?? []) {
      if (l.last && l.router && l.switch) m.set(pairKey(l.router, l.switch), { ...l.last, site: s.site, wan: l.label, hub: sdwan.hub })
    }
  }
  if (!m.size) return data
  return { ...data, links: data.links.map((l) => (m.has(pairKey(l.source, l.target)) ? { ...l, wan_rtt: m.get(pairKey(l.source, l.target)) } : l)) }
}

// Trang Sơ đồ mạng
export default function TopologyPage() {
  const location = useLocation()
  const v = useNetworkView()
  const theme = useTheme()
  const [showSegments, setShowSegments] = useState(true)
  const [showCtl, setShowCtl] = useState(false)
  const flow = useFlowEffect()
  const [sdwan] = useSdwan(15000)
  const telemetry = useTelemetry(v.ready && v.isRunning ? v.key : null)
  const { scope, viewData, vlans } = v
  const { codes, nodeSites } = scope
  const day0 = useMemo(() => day0Segments(day0Sites(viewData?.nodes), new Set(vlans.flatMap((x) => x.members))), [viewData, vlans])
  const segVlans = useMemo(() => [...vlans, ...day0], [vlans, day0])
  const colors = useMemo(() => {
    const m = vlanColorMap(vlans, theme)
    day0.forEach((d) => m.set(d.vlanId, day0SegColor(d)))
    return m
  }, [vlans, day0, theme])
  const scopedData = useMemo(() => graphInScope(viewData, codes, nodeSites), [viewData, codes, nodeSites])
  const ctlKinds = useMemo(() => controllerKinds(scopedData), [scopedData])
  const wanLive = v.isRunning && sdwan?.network_key === v.key ? sdwan : null
  const diagramData = useMemo(() => withWanRtt(withControllers(scopedData, showCtl), wanLive), [scopedData, showCtl, wanLive])
  const offline = useMemo(() => offlineNodes(viewData), [viewData])
  const diagramNames = useMemo(() => deviceNames(diagramData, vlans), [diagramData, vlans])

  if (new URLSearchParams(location.search).has('intent')) return <Navigate to={`/policy/create${location.search}`} replace />
  if (!v.ready) return <NetworkGate view={v} />
  const { key, isRunning, liveData, canWrite, manage, netParam, onosFallback, intents } = v
  const ctlName = ctlKinds.sdn && ctlKinds.sdwan ? 'controller' : ctlKinds.sdwan ? 'SD-WAN controller' : 'SDN controller'

  return (
    <div className="page">
      <div className="card topo-card">
        <div className="topo-toolbar">
          <span className="topo-meta">
            {liveData ? `Mạng đang chạy: ${liveData.label ?? liveData.name} · cập nhật mỗi giây` : viewData ? 'Mạng chưa chạy — sơ đồ theo file topo' : ''}
            {scope.codes && viewData && ` · ${scope.label}`}
          </span>
          {!isRunning && manage && <Link to={netLink('/system/lab', netParam)} className="small">Tình trạng mạng mô phỏng →</Link>}
          {onosFallback && <span className="badge badge-danger" title={onosFallback}>Mất kết nối ONOS · switch SDN chạy dự phòng</span>}
          {scope.readOnly && <span className="badge" title="Bạn được cấp quyền xem sơ đồ chi nhánh này nhưng không quản lý nó">Chỉ xem</span>}
          {liveData && <TelemetryBadge data={telemetry.data} error={telemetry.error} />}
          <Link to={netLink('/policy/intents', netParam)} className="small">Danh sách intent →</Link>
          {(ctlKinds.sdn || ctlKinds.sdwan) && (
            <button type="button" className="btn btn-ghost btn-sm topo-ctl-btn" style={{ marginLeft: 'auto' }} aria-pressed={showCtl}
              title={ctlKinds.sdwan ? 'Controller SD-WAN là backend IBN: chọn đường, đo SLA cho router biên' : 'Controller OpenFlow mà các switch đang nối tới'}
              onClick={() => setShowCtl((x) => !x)}>
              <Icon name="controller" size={16} /> {showCtl ? 'Ẩn' : 'Hiện'} {ctlName}
            </button>
          )}
          <label className="check" style={ctlKinds.sdn || ctlKinds.sdwan ? undefined : { marginLeft: 'auto' }}>
            <input type="checkbox" checked={showSegments} onChange={(e) => setShowSegments(e.target.checked)} /> Hiện phân đoạn
          </label>
          <label className="check" title={flow.reduced ? 'Đang tắt vì máy đặt chế độ giảm chuyển động' : 'Dây đang có lưu lượng thì nét chạy, ba mức tốc độ: dưới 1, từ 1 đến 10, từ 10 Mbps'}>
            <input type="checkbox" checked={flow.on} disabled={flow.reduced} onChange={(e) => setFlowOn(e.target.checked)} /> Hiệu ứng lưu lượng
          </label>
        </div>
        {viewData ? (
          <Diagram data={diagramData} isLive={!!liveData} vlans={segVlans} intents={intents} names={diagramNames} offline={offline} colors={colors} showSegments={showSegments} flow={flow.on}
            viewKey={`${key}:${!!liveData}:${scope.code || (scope.allowed ?? []).join(',')}`} networkKey={key} canEdit={canWrite && !scope.managed} scoped={!!scope.codes} />
        ) : (
          <div className="topo-body">
            <div className="topo-canvas">
              <EmptyState
                title={isRunning ? 'Đang chờ trạng thái mạng...' : 'Chưa xem được sơ đồ của mạng này'}
                hint={isRunning ? 'netlab-agent ghi trạng thái mỗi giây.' : 'Mạng có sẵn của Mininet (không có file topo) chỉ xem được khi đang chạy.'}
              >
                {!isRunning && manage && <LabLink netParam={netParam} />}
              </EmptyState>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
