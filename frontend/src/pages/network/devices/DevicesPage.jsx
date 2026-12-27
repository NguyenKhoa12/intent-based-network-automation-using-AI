import { useState } from 'react'
import TablePage from '../../../components/ui/TablePage'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import { segmentLabel } from '../../../utils/segment'
import { dpidOf, ROLE_DESC, roleShort } from '../../../utils/devices'
import DeviceInfo from '../../../components/network/DeviceInfo'
import DeviceScreen from './DeviceScreen'
import NetworkGate from '../../../components/network/NetworkGate'
import { useNetworkView } from '../../../data/useNetworkView'
import { fmtAgo, fmtBytes, fmtTime, networkTitle } from '../../../utils/format'
import { useUnregistered } from './useUnregistered'
import { useSwitchStats, useTelemetry } from '../../../data/useTelemetry'
import { telemetryDetail } from '../../../utils/telemetry'

const TYPE_BADGE = { switch: 'badge-primary', router: 'badge-primary', host: '', controller: 'badge-warning' }
const GUESS = { core: 'Core', distribution: 'Distribution', access: 'Access', leaf: 'Leaf', wan: 'Nhà mạng WAN', single: 'Switch đơn' }

// Chi tiết thiết bị nối vào controller mà chưa khai báo trong sơ đồ mạng
function ForeignInfo({ item: u, names, onClose }) {
  const hw = [u.mfr, u.hw, u.sw].filter(Boolean).join(' · ')
  return (
    <Modal title={u.desc ?? u.id} onClose={onClose}>
      <div className="modal-body">
        <p>
          <span className="badge badge-warning">Chưa khai báo</span>{' '}
          <span className="badge">{u.status === 'lost' ? 'Mất kết nối' : 'Đang nối controller'}</span>
        </p>
        <p className="mt">
          {u.kind_label} này đã nối vào controller ONOS nhưng không có trong sơ đồ mạng, nên hệ thống không cấu hình VLAN, chính sách
          hay intent cho nó. Thiết bị hợp lệ thì khai báo vào sơ đồ mạng để hệ thống quản lý; thiết bị lạ thì ngắt khỏi mạng. Cảnh
          báo ở Giám sát › Cảnh báo tự đóng khi thiết bị rời controller.
        </p>
        <dl className="kv small" style={{ marginTop: 12 }}>
          <dt>Mã thiết bị ONOS</dt><dd className="mono">{u.id}</dd>
          <dt>Loại</dt><dd>{u.kind_label}</dd>
          {hw && <><dt>Hãng / phần cứng</dt><dd>{hw}</dd></>}
          {u.serial && u.serial !== 'None' && <><dt>Số serial</dt><dd className="mono">{u.serial}</dd></>}
          <dt>Địa chỉ nối controller</dt><dd className="mono">{u.address ?? '—'}</dd>
          {u.protocol && <><dt>Giao thức</dt><dd className="mono">{u.protocol}</dd></>}
          <dt>Vị trí</dt>
          <dd>
            {u.links.length === 0 ? 'Chưa thấy nối với switch nào của mạng' : u.links.map((l) => (
              <div key={`${l.port}-${l.switch}-${l.iface}`}>
                Cổng {l.port} ↔ <span className="mono">{l.iface}</span> của {names.get(l.switch)?.title ?? l.switch}{l.direct ? '' : ' (qua switch khác)'}
              </div>
            ))}
          </dd>
          <dt>Thấy lần đầu</dt><dd>{fmtTime(u.first_seen * 1000)}</dd>
          <dt>Thấy lần cuối</dt><dd>{u.status === 'lost' ? fmtTime(u.last_seen * 1000) : 'Đang nối'}</dd>
        </dl>
      </div>
    </Modal>
  )
}

// Bốn ô tổng hợp như dashboard NMS: switch đang chạy, tổng flow, cổng đang lên, bản ghi telemetry
function SwitchSummary({ switches, stats, telemetry, scoped }) {
  const rows = switches.map((n) => stats.data?.switches?.[n.id]).filter(Boolean)
  const sum = (k) => rows.reduce((a, r) => a + (r[k] ?? 0), 0)
  const ready = !!stats.data
  const online = rows.filter((r) => r.ports_up > 0).length
  const tiles = [
    ['Switch đang chạy', ready ? `${online}/${switches.length}` : '—', 'Có ít nhất một cổng đang lên', ready ? (online < switches.length ? 'dot-warn' : 'dot-up') : ''],
    ['Tổng flow OpenFlow', ready ? sum('flows').toLocaleString('vi-VN') : '—', ready ? `Trên ${rows.length} switch (ovs-ofctl dump-aggregate)` : 'ovs-ofctl dump-aggregate', ready ? 'dot-up' : ''],
    ['Cổng switch đang lên', ready ? `${sum('ports_up')}/${sum('ports')}` : '—',
      ready ? `Nhận ${fmtBytes(sum('rx_bytes'))} · gửi ${fmtBytes(sum('tx_bytes'))} từ lúc dựng mạng` : 'Bộ đếm cổng của các switch', ready ? (sum('ports_up') < sum('ports') ? 'dot-warn' : 'dot-up') : ''],
    ['Bản ghi telemetry', telemetry.data ? telemetry.data.total.toLocaleString('vi-VN') : '—',
      telemetry.data ? `${telemetry.data.live ? 'Đang thu' : 'Tạm dừng'}${scoped ? ' · toàn mạng' : ''} · đo WAN, lưu lượng, sức khỏe` : telemetry.error ?? '', telemetry.data ? (telemetry.data.live ? 'dot-up' : 'dot-warn') : ''],
  ]
  return (
    <>
      <div className="stat-grid">
        {tiles.map(([label, value, meta, led]) => (
          <div className="card stat-card" key={label} title={label === 'Bản ghi telemetry' ? telemetryDetail(telemetry.data) : undefined}>
            <div className="stat-label"><span className={'dot ' + led} />{label}</div>
            <div className="stat-value">{value}</div>
            {meta && <div className="stat-meta">{meta}</div>}
          </div>
        ))}
      </div>
      {stats.error && <p className="muted small" style={{ margin: '-8px 0 16px' }}>Chưa đọc được số liệu switch: {stats.error}</p>}
    </>
  )
}

// Danh sách thiết bị, lọc theo loại và chi nhánh
function DeviceList({ top, data, isLive, names, vlans, intents, note, networkKey, device, onOpen, canWrite, nodeIn, nodeSites = {}, sites = [],
  unregistered = [], stats = { data: null } }) {
  const [type, setType] = useState('')
  const [foreignId, setForeignId] = useState(null)
  const [site, setSite] = useState('')
  const siteName = Object.fromEntries((sites ?? []).map((x) => [x.code, x.name]))
  const [viewing, setViewing] = useState(null)
  const nodes = data?.nodes ?? []
  const links = data ? data.links.filter((l) => l.kind !== 'control') : []
  const vlanOf = (id) => vlans.find((v) => v.members.includes(id))
  const day0Names = Object.fromEntries(nodes.flatMap((n) => (n.zones ?? []).filter((z) => z.vlan != null).map((z) => [z.vlan, z.label])))
  const segmentCell = (n) => {
    if (n.type === 'host') {
      const v = vlanOf(n.id)
      if (v || n.vlan == null) return segmentLabel(v)
      return `VLAN ${n.vlan}${day0Names[n.vlan] ? ` · ${day0Names[n.vlan]}` : ''}`
    }
    const subifs = (n.zones ?? []).filter((z) => z.vlan != null && !z.routed).length
    if (n.type === 'router' && subifs) return n.l3core ? `${subifs} SVI (VLAN)` : `${subifs} VLAN (cổng con)`
    if (n.type === 'controller') return 'Quản trị ngoài băng'
    return '—'
  }

  const rows = nodes
    .filter((n) => !nodeIn || nodeIn(n.id))
    .filter((n) => !site || (site === '-' ? !nodeSites[n.id] : nodeSites[n.id] === site))
    .filter((n) => !type || n.type === type)
    .map((n) => {
      const d = names.get(n.id)
      const mine = links.filter((l) => l.source === n.id || l.target === n.id)
      const down = mine.filter((l) => l.up === false).length
      let status = <span key="s" className="muted">Chưa chạy</span>
      if (isLive) {
        status = down ? (
          <span key="s" className="nowrap"><span className="dot dot-down" />{down} liên kết mất</span>
        ) : (
          <span key="s" className="nowrap"><span className="dot dot-up" />Hoạt động</span>
        )
      }
      const open = () => (n.type === 'controller' ? setViewing(n.id) : onOpen(n.id))
      const zone = n.zone != null ? data?.zone_labels?.[n.zone] : null
      const sw = n.type === 'switch' ? stats.data?.switches?.[n.id] : null
      const dpid = n.type === 'switch' && isLive ? dpidOf(n) : null
      return [
        <div key="n" className="dev-name">
          <button type="button" className="link-btn plain" onClick={open}><b>{d?.title ?? n.id}</b></button>
          {d && d.title !== n.id && <div className="cell-sub mono">{n.id}</div>}
          {dpid && <div className="cell-sub mono" title="DPID của switch trên OpenFlow">DPID {dpid}</div>}
        </div>,
        <div key="t">
          <span className={'badge ' + TYPE_BADGE[n.type]} title={ROLE_DESC[d?.role]}>{roleShort(d?.role, n.type)}</span>
          {(n.role_guess || zone) && (
            <div className="cell-sub wrap role-sub">
              {n.role_guess && (
                <span title="AI (CD03): suy ra từ cấu trúc đồ thị (bậc, độ trung gian, số host...), không dựa vào tên">
                  AI: {GUESS[n.role_guess] ?? n.role_guess}{n.role_conf != null && ` ${Math.round(n.role_conf * 100)}%`}
                  {d?.role && n.role_guess !== d.role && ['core', 'distribution', 'access'].includes(d.role) && <span className="text-warn"> · khác</span>}
                </span>
              )}
              {n.role_guess && zone && ' · '}
              {zone && <span>Vùng: {zone}</span>}
            </div>
          )}
        </div>,
        <span key="si" className="small nowrap" title={siteName[nodeSites[n.id]]}>{nodeSites[n.id] ?? <span className="muted">Dùng chung</span>}</span>,
        <div key="ip">
          <span className="mono">{n.ip ?? '—'}</span>
          {n.mac && <div className="cell-sub mono">{n.mac}</div>}
        </div>,
        segmentCell(n),
        <div key="pf" className="nowrap">
          <div>{n.type === 'controller' ? '—' : `${mine.length} cổng`}</div>
          {sw?.flows != null && <div className="cell-sub" title="Số flow OpenFlow đang cài trên switch (ovs-ofctl dump-aggregate)">{sw.flows.toLocaleString('vi-VN')} flow</div>}
        </div>,
        sw ? (
          <div key="by" className="small" title="Tổng byte switch nhận / gửi trên mọi cổng từ lúc dựng mạng (bộ đếm cổng)">
            <div className="nowrap">↓ {fmtBytes(sw.rx_bytes)}</div>
            <div className="nowrap">↑ {fmtBytes(sw.tx_bytes)}</div>
          </div>
        ) : '—',
        status,
        <button key="d" type="button" className="icon-btn" aria-label={`Mở ${n.id}`} title={n.type === 'controller' ? 'Chi tiết' : 'Mở màn hình thiết bị: cổng, định tuyến, chính sách, cấu hình đang chạy'} onClick={open}>
          <Icon name="logs" size={16} />
        </button>,
      ]
    })

  const foreignRows = unregistered
    .filter((u) => !nodeIn || (u.switch && nodeIn(u.switch)))
    .filter((u) => !site || (site !== '-' && u.site === site))
    .filter((u) => !type || type === 'unregistered' || (type === 'switch' && u.type === 'SWITCH') || (type === 'router' && u.type === 'ROUTER'))
    .map((u) => [
      <div key="n" className="dev-name">
        <button type="button" className="link-btn plain" onClick={() => setForeignId(u.id)}><b>{u.desc ?? u.id}</b></button>
        {u.desc && <div className="cell-sub mono">{u.id}</div>}
      </div>,
      <div key="t">
        <span className="badge badge-warning" title="Nối vào controller nhưng không có trong sơ đồ mạng: hệ thống không cấu hình thiết bị này">Chưa khai báo</span>
        <div className="cell-sub">{u.kind_label}{u.hw ? ` · ${u.hw}` : ''}</div>
      </div>,
      <span key="si" className="small nowrap" title={siteName[u.site]}>{u.site ?? <span className="muted">Chưa rõ</span>}</span>,
      <span key="ip" className="mono" title="Địa chỉ thiết bị dùng để nối controller">{u.address ?? '—'}</span>,
      '—',
      `${u.links.length} cổng`,
      '—',
      u.status === 'lost' ? (
        <span key="s" className="nowrap" title={`Thấy lần cuối ${fmtTime(u.last_seen * 1000)}`}><span className="dot dot-down" />Mất kết nối · {fmtAgo(u.last_seen * 1000)}</span>
      ) : (
        <span key="s" className="nowrap"><span className="dot dot-warn" />Đang nối controller</span>
      ),
      <button key="d" type="button" className="icon-btn" aria-label={`Chi tiết ${u.id}`} title="Chi tiết thiết bị chưa khai báo" onClick={() => setForeignId(u.id)}>
        <Icon name="logs" size={16} />
      </button>,
    ])

  const screen = device && (!nodeIn || nodeIn(device)) && nodes.find((n) => n.id === device && n.type !== 'controller')
  if (screen) {
    return (
      <div className="page">
        {top}
        <DeviceScreen key={`${networkKey}|${device}`} networkKey={networkKey} nodeId={device} data={data} isLive={isLive} names={names}
          intents={intents} canWrite={canWrite} onBack={() => onOpen(null)} />
      </div>
    )
  }

  const node = viewing && nodes.find((n) => n.id === viewing)
  const foreign = foreignId && unregistered.find((u) => u.id === foreignId)
  return (
    <>
      <TablePage
        top={top}
        columns={['Thiết bị', 'Vai trò', 'Chi nhánh', 'Địa chỉ IP / MAC', 'Phân đoạn', 'Cổng / flow', 'Đã nhận / gửi', 'Trạng thái', '']}
        rows={[...foreignRows, ...rows]}
        filters={
          <>
          {!nodeIn && sites?.length > 0 && (
            <select className="input" aria-label="Lọc chi nhánh" value={site} onChange={(e) => setSite(e.target.value)}>
              <option value="">Mọi chi nhánh</option>
              {sites.map((x) => <option key={x.code} value={x.code}>{x.code} · {x.city || x.name}</option>)}
              <option value="-">Hạ tầng dùng chung (nhà mạng, Internet, controller)</option>
            </select>
          )}
          <select className="input" aria-label="Lọc loại" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">Mọi loại</option>
            <option value="router">Router</option>
            <option value="switch">Switch</option>
            <option value="host">Host</option>
            <option value="controller">Controller</option>
            <option value="unregistered">Chưa khai báo</option>
          </select>
          </>
        }
        emptyTitle={data ? 'Không có thiết bị' : 'Chưa xem được thiết bị của mạng này'}
        emptyHint={data ? undefined : 'Mạng có sẵn của Mininet chỉ xem được khi đang chạy.'}
        note={note}
      />
      {node && (
        <Modal title={names.get(node.id)?.title ?? node.id} onClose={() => setViewing(null)} wide>
          <div className="modal-body" style={{ padding: 0 }}>
            <DeviceInfo node={node} data={data} names={names} vlans={vlans} intents={intents} isLive={isLive} />
          </div>
        </Modal>
      )}
      {foreign && <ForeignInfo item={foreign} names={names} onClose={() => setForeignId(null)} />}
    </>
  )
}

// Trang Thiết bị
export default function DevicesPage() {
  const v = useNetworkView()
  const unregistered = useUnregistered(v.ready && v.isRunning ? v.key : null)
  const stats = useSwitchStats(v.ready && v.isRunning ? v.key : null)
  const telemetry = useTelemetry(v.ready && v.isRunning ? v.key : null)
  if (!v.ready) return <NetworkGate view={v} />
  const { liveData } = v
  const switches = (v.viewData?.nodes ?? []).filter((n) => n.type === 'switch' && (!v.nodeIn || v.nodeIn(n.id)))
  return (
    <DeviceList names={v.names} vlans={v.vlans} intents={v.intents} data={v.viewData} isLive={!!liveData} networkKey={v.key} device={v.device}
      onOpen={v.openDevice} canWrite={v.canWrite} nodeIn={v.nodeIn} nodeSites={v.nodeSites}
      sites={v.scope.data?.sites} unregistered={unregistered} stats={stats}
      top={liveData && !v.device && <SwitchSummary switches={switches} stats={stats} telemetry={telemetry} scoped={!!v.nodeIn} />}
      note={liveData && <p>{networkTitle(liveData.label ?? liveData.name)} · cập nhật {new Date(liveData.updated_at * 1000).toLocaleTimeString('vi-VN')}</p>} />
  )
}
