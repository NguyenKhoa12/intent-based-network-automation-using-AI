import CodeBlock from '../ui/CodeBlock'
import { segmentLabel } from '../../utils/segment'
import { dpidOf, intentFlows, nameWithTech, ROLE_DESC } from '../../utils/devices'

// Thông tin thiết bị đang chọn trên sơ đồ: cổng, phân đoạn, intent, flow
export default function DeviceInfo({ node, data, names, vlans, intents, isLive }) {
  const typeOf = Object.fromEntries(data.nodes.map((n) => [n.id, n.type]))
  const links = data.links.filter((l) => l.kind !== 'control' && (l.source === node.id || l.target === node.id))
  const vlanOf = (h) => vlans.find((v) => v.members.includes(h))
  const blocks = intents.filter((i) => i.type === 'block' && i.enabled && (i.params.src === node.id || i.params.dst === node.id))
  const flows = node.type === 'switch' ? intentFlows(intents, node.id) : []
  const role = names.get(node.id)?.role
  const managed = node.type === 'controller' ? data.links.filter((l) => l.kind === 'control' && l.source === node.id).map((l) => l.target) : []

  const wanOf = Object.fromEntries(data.nodes.filter((n) => n.wan).map((n) => [n.id, n.wan]))
  const fabricOf = Object.fromEntries(data.nodes.filter((n) => n.fabric).map((n) => [n.id, n.fabric]))
  const portRole = (other) => {
    if (typeOf[other] === 'switch' && typeOf[node.id] === 'switch') return 'trunk (VLAN cần đi qua)'
    if (typeOf[other] === 'router' || typeOf[node.id] === 'router') {
      if (fabricOf[other] || fabricOf[node.id]) {
        return typeOf[other] === 'switch' || typeOf[node.id] === 'switch' ? 'trunk tới leaf (VLAN ↔ VNI)' : 'underlay lớp 3'
      }
      const w = wanOf[other] ?? wanOf[node.id]
      return w ? `WAN ${w.toUpperCase()}` : 'LAN của site'
    }
    const host = typeOf[other] === 'host' ? other : typeOf[node.id] === 'host' ? node.id : null
    if (!host) return ''
    const v = vlanOf(host)
    return v ? `access ${segmentLabel(v)} (${v.untagged ? 'không gắn tag' : `VLAN ${v.vlanId}`})` : 'access LAN mặc định'
  }

  return (
    <>
      <div className="card-body">
        <dl className="kv small">
          <dt>Tên kỹ thuật</dt><dd className="mono">{node.id}</dd>
          <dt>Vai trò</dt><dd>{ROLE_DESC[role] ?? node.type}</dd>
          {node.ip && <><dt>IP</dt><dd className="mono">{node.ip}</dd></>}
          {node.mac && <><dt>MAC</dt><dd className="mono">{node.mac}</dd></>}
          {node.type === 'controller' && (
            <>
              <dt>Chức năng</dt>
              <dd>{node.virtual
                ? 'Controller SD-WAN (backend IBN): cài chính sách chọn đường theo ứng dụng lên router biên, đo SLA từng đường WAN và tự chuyển đường khi vi phạm'
                : 'SDN controller: điều khiển switch qua OpenFlow, cài flow theo intent'}</dd>
              <dt>{node.virtual ? 'Router quản lý' : 'Switch quản lý'} ({managed.length})</dt>
              <dd>{managed.map((id) => nameWithTech(names, id)).join(', ') || '—'}</dd>
              {node.of_port && <><dt>OpenFlow</dt><dd className="mono">{node.ip ?? '127.0.0.1'}:{node.of_port}</dd></>}
              {node.rest && <><dt>REST API</dt><dd className="mono">{node.rest}</dd></>}
              {node.mgmt === 'out-of-band' && (
                <><dt>Kênh điều khiển</dt><dd>Ngoài băng: switch nối controller qua mạng quản trị của máy ảo, không đi trên dây dữ liệu của mạng</dd></>
              )}
            </>
          )}
          {node.type === 'router' && node.site &&<><dt>Site</dt><dd>{node.site}{node.hub ? ' (hub)' : ''}</dd></>}
          {node.type === 'switch' && isLive && <><dt>DPID</dt><dd className="mono">{dpidOf(node)}</dd></>}
          {node.type === 'host' && <><dt>Phân đoạn</dt><dd>{segmentLabel(vlanOf(node.id), { long: true })}</dd></>}
          {node.type === 'host' && (
            <>
              <dt>Bị chặn với</dt>
              <dd>{blocks.length ? blocks.map((b) => `${b.params.src === node.id ? b.params.dst : b.params.src} (#${b.id})`).join(', ') : 'không'}</dd>
            </>
          )}
        </dl>
      </div>
      {node.type !== 'controller' && (
        <div className="card-body">
          <h4>Liên kết ({links.length})</h4>
          {links.map((l) => {
            const other = l.source === node.id ? l.target : l.source
            return (
              <div key={l.source + l.target + (l.iface ?? '')} className="small" style={{ padding: '4px 0' }}>
                {isLive && <span className={'dot ' + (l.up === false ? 'dot-down' : 'dot-up')} />}
                {nameWithTech(names, other)}
                {l.iface && <span className="muted mono"> · {l.iface}</span>}
                <span className="muted"> · {portRole(other)}</span>
                {typeof l.mbps === 'number' && <span className="muted"> · {l.mbps.toFixed(2)} Mbps</span>}
                {l.up === false && <span className="muted"> · mất</span>}
              </div>
            )
          })}
        </div>
      )}
      {node.type === 'switch' && isLive && (
        <div className="card-body">
          <h4>Flow do intent cài trên switch này ({flows.length})</h4>
          {flows.length ? <CodeBlock lines={flows.flatMap((f) => [`# ${f.intent}`, f.line])} /> : <p className="muted small">Không có (flow chỉ có khi có intent chặn truy cập).</p>}
          <h4 style={{ marginTop: 12 }}>Xem flow thật trong máy ảo</h4>
          <CodeBlock lines={[`sudo ovs-ofctl -O OpenFlow13 dump-flows ${node.id}`]} />
        </div>
      )}
    </>
  )
}
