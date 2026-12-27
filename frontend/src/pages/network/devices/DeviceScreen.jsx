import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import CodeBlock from '../../../components/ui/CodeBlock'
import EmptyState from '../../../components/ui/EmptyState'
import GroupTable from '../../../components/ui/GroupTable'
import Icon from '../../../components/ui/Icon'
import PortPanel from './PortPanel'
import { getDeviceView } from '../../../api/nms'
import { iconOf, nameWithTech, ROLE_DESC } from '../../../utils/devices'
import { hostSort } from '../../../utils/lan'

const SECTIONS = {
  ports: { label: 'Cổng', icon: 'lan' },
  routes: { label: 'Định tuyến', icon: 'sdwan' },
  policy: { label: 'Chính sách tường lửa', icon: 'shield' },
  ha: { label: 'Dự phòng gateway', icon: 'refresh' },
  firewall: { label: 'Luật iptables', icon: 'lock' },
  nat: { label: 'NAT', icon: 'deploy' },
  arp: { label: 'Bảng ARP', icon: 'idcard' },
  services: { label: 'Dịch vụ mạng', icon: 'database' },
  mac: { label: 'Bảng MAC', icon: 'database' },
  flows: { label: 'Flow OpenFlow', icon: 'controller' },
  config: { label: 'Cấu hình đang chạy', icon: 'config' },
}
const SECTIONS_OF = {
  switch: ['ports', 'mac', 'flows', 'config'],
  router: ['ports', 'routes', 'ha', 'policy', 'firewall', 'nat', 'arp', 'services', 'config'],
  host: ['ports', 'routes', 'arp', 'services', 'config'],
}
const GROUP_ORDER = ['physical', 'bond', 'vlan', 'tunnel', 'bridge', 'loopback', 'internal', 'other']
const GROUP_LABELS = {
  physical: 'Cổng vật lý', bond: 'Gộp kênh', vlan: 'Cổng con VLAN (802.1Q)', tunnel: 'Đường hầm', bridge: 'Bridge',
  loopback: 'Loopback', internal: 'Cổng nội bộ', other: 'Khác',
}
const STATE_GROUPS = [['up', 'Đang lên'], ['down', 'Mất liên kết'], ['unknown', 'Không rõ']]
const WAN_ORDER = ['mpls', 'internet', 'lte']
const WAN_WORD = { mpls: 'MPLS', internet: 'Internet', lte: 'LTE' }
const PROTO = { kernel: 'Kết nối trực tiếp', static: 'Tĩnh', boot: 'Tĩnh', 27: 'Intent (gateway)' }

// Trạng thái lên / xuống -> khóa hiển thị
const stateKey = (up) => (up === true ? 'up' : up === false ? 'down' : 'unknown')
// Mbps -> chuỗi số kiểu Việt Nam
const fmtMbps = (v) => (typeof v === 'number' ? v.toLocaleString('vi-VN', { maximumFractionDigits: 2 }) : '—')
const enc = encodeURIComponent

// Số byte -> chữ ngắn (B, KB, MB, GB, TB).
function bytesText(n) {
  if (n < 1024) return `${n} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let v = n / 1024
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i += 1
  }
  return `${v.toLocaleString('vi-VN', { maximumFractionDigits: 1 })} ${units[i]}`
}

// Câu intent điền sẵn cho nút "Tạo mới" theo loại thiết bị.
function createItems(kind, node, hosts, wans) {
  const id = node.id
  if (kind === 'host') {
    return [
      ['Đưa máy này vào một VLAN', `Gán ${id} vào VLAN`],
      ['Đưa máy này vào một LAN riêng', `Đưa ${id} vào LAN`],
      ['Chặn máy này truy cập máy khác', `Chặn ${id} truy cập`],
      ['Giới hạn băng thông của máy này', `Giới hạn băng thông ${id} còn 10 Mbps`],
    ]
  }
  if (kind === 'switch') {
    if (node.wan) return []
    const items = [['Tạo LAN mới: 2 host mới nối vào switch này', `Tạo LAN gồm 2 host mới nối vào ${id}`]]
    if (hosts.length) items.push([`Tạo VLAN cho các máy nối vào switch này (${hosts.length})`, `Tạo VLAN cho ${hosts.join(', ')}`])
    return items
  }
  if (node.site && !node.hub && wans.length) {
    const [a, b] = wans.map((w) => WAN_WORD[w])
    const via = `đi ${a}${b ? `, dự phòng ${b}` : ''}`
    return [
      [`Chọn đường cho thoại tại ${node.site}`, `Thoại tại ${node.site} ${via}, trễ 100 ms`],
      [`Chọn đường cho mọi lưu lượng tại ${node.site}`, `Mọi lưu lượng tại ${node.site} ${via}`],
    ]
  }
  return []
}

// Nút mở menu thả xuống
function MenuButton({ label, icon, items, onPick, disabled }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="menu-wrap" onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setOpen(false)}
      onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}>
      <button type="button" className="btn btn-sm" aria-haspopup="menu" aria-expanded={open} disabled={disabled} onClick={() => setOpen((o) => !o)}>
        <Icon name={icon} size={15} /> {label} <span aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className="menu-pop" role="menu">
          {items.map(([text, sentence]) => (
            <button key={text} type="button" role="menuitem" onClick={() => { setOpen(false); onPick(sentence) }}>
              {text}
              {sentence && <span className="menu-sub">{sentence}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

// Màn hình chi tiết thiết bị kiểu FortiGate: cổng, định tuyến, ARP, flow, tường lửa
export default function DeviceScreen({ networkKey, nodeId, data, isLive, names, intents, canWrite, onBack }) {
  const navigate = useNavigate()
  const node = data.nodes.find((n) => n.id === nodeId)
  const kind = node.type === 'switch' ? 'switch' : node.type === 'router' ? 'router' : 'host'
  const isSwitch = kind === 'switch'
  const [section, setSection] = useState('ports')
  const [selected, setSelected] = useState(null)
  const [query, setQuery] = useState('')
  const [groupBy, setGroupBy] = useState('type')
  const [busy, setBusy] = useState('')

  const reqKey = `${networkKey}|${nodeId}`
  const [res, setRes] = useState({ key: null, view: null, error: '' })
  const seq = useRef(0)
  const fetchView = useCallback((fresh) => {
    const my = ++seq.current
    return getDeviceView(networkKey, nodeId, fresh).then(
      (v) => { if (my === seq.current) setRes({ key: reqKey, view: v, error: '' }) },
      (e) => { if (my === seq.current) setRes((r) => ({ key: reqKey, view: r.key === reqKey ? r.view : null, error: e.message })) },
    )
  }, [networkKey, nodeId, reqKey])
  useEffect(() => {
    if (isLive) fetchView(false)
  }, [isLive, fetchView])
  const view = isLive && res.key === reqKey ? res.view : null
  const error = isLive && res.key === reqKey ? res.error : ''
  const loading = isLive && res.key !== reqKey
  const refresh = () => {
    setBusy('refresh')
    fetchView(true).finally(() => setBusy(''))
  }

  const links = useMemo(() => data.links.filter((l) => l.kind !== 'control'), [data])
  const typeOf = useMemo(() => Object.fromEntries(data.nodes.map((n) => [n.id, n])), [data])
  const mine = useMemo(() => links.filter((l) => l.source === nodeId || l.target === nodeId), [links, nodeId])
  const peerOf = (l) => (l.source === nodeId ? l.target : l.source)

  const rows = useMemo(() => {
    if (!view) {
      return mine.map((l, i) => ({
        name: `Cổng ${i + 1}`, group: 'physical', port: i + 1, peer: l.source === nodeId ? l.target : l.source,
        up: isLive ? l.up !== false : null, ips: [], trunks: [], bridge_vlan: [], members: [],
      }))
    }
    return view.interfaces.map((r) => {
      if (r.group !== 'physical') return r
      const byIface = isSwitch ? r.name : r.peer_iface
      const l = (byIface && links.find((x) => x.iface === byIface))
        ?? links.find((x) => !x.iface && ((x.source === nodeId && x.target === r.peer) || (x.target === nodeId && x.source === r.peer)))
      if (!l) return r
      return { ...r, up: l.up !== false, mbps: l.mbps, rx_mbps: isSwitch ? l.rx_mbps : l.tx_mbps, tx_mbps: isSwitch ? l.tx_mbps : l.rx_mbps, errs: l.errs, drops: l.drops }
    })
  }, [view, mine, links, nodeId, isSwitch, isLive])

  const physical = rows.filter((r) => r.group === 'physical')
  const upCount = physical.filter((r) => r.up === true).length
  const sel = rows.find((r) => r.name === selected) ?? null
  const hostsHere = mine.map(peerOf).filter((p) => typeOf[p]?.type === 'host').sort(hostSort)
  const wans = WAN_ORDER.filter((w) => mine.some((l) => typeOf[peerOf(l)]?.wan === w))
  const created = canWrite ? createItems(kind, node, hostsHere, wans) : []
  const title = names.get(nodeId)?.title ?? nodeId
  const role = ROLE_DESC[names.get(nodeId)?.role] ?? (kind === 'router' ? 'Router' : kind === 'switch' ? 'Switch' : 'Host')

  const openIntent = (sentence) =>
    navigate(`/policy/create?network=${enc(networkKey)}&intent=${enc(sentence)}`)

  const editHost = sel && sel.group === 'physical' ? (kind === 'host' ? nodeId : sel.peer_type === 'host' || typeOf[sel.peer]?.type === 'host' ? sel.peer : null) : null

  const intentRef = (id) => {
    if (id == null) return <span className="muted small" title="Cấu hình nền: dựng khi chạy mạng theo file topo, không thuộc intent nào">nền</span>
    const it = intents.find((i) => i.id === id)
    return (
      <Link to={`/policy/intents?network=${enc(networkKey)}`} className="badge badge-primary" title={it?.text ?? `Intent #${id} (không còn trong cấu hình hiện tại)`}
        onClick={(e) => e.stopPropagation()}>
        #{id}
      </Link>
    )
  }
  const owner = (e) => (e.owner
    ? <span>{nameWithTech(names, e.owner)}{e.owner_ips?.length > 0 && <span className="muted mono small"> · {e.owner_ips.join(', ')}</span>}</span>
    : <span className="badge badge-warning" title="MAC không thuộc thiết bị nào của mạng">Không rõ</span>)

  const q = query.trim().toLowerCase()
  const match = (r) => !q || [r.name, r.peer, r.peer && names.get(r.peer)?.title, r.peer_iface, r.mode, r.mac, r.parent, r.remote, ...(r.ips ?? [])]
    .some((x) => x && String(x).toLowerCase().includes(q))
  const shownRows = rows.filter(match)
  const portGroups = groupBy === 'type'
    ? GROUP_ORDER.map((g) => ({ key: g, label: GROUP_LABELS[g], rows: shownRows.filter((r) => r.group === g) }))
    : groupBy === 'state'
      ? STATE_GROUPS.map(([k, label]) => ({ key: k, label, rows: shownRows.filter((r) => stateKey(r.up) === k) }))
      : [{ key: null, rows: shownRows }]

  const portCols = [
    {
      key: 'name', label: 'Tên', sort: (r) => r.name,
      render: (r) => <span className="nowrap"><span className={'dot ' + (r.up === true ? 'dot-up' : r.up === false ? 'dot-down' : '')} /><b className="mono">{r.name}</b></span>,
    },
    {
      key: 'peer', label: 'Nối tới', sort: (r) => r.peer ?? r.parent ?? r.remote ?? null,
      render: (r) => {
        if (r.group === 'physical') {
          return <>{nameWithTech(names, r.peer)}{r.peer_iface && <div className="muted mono small">{r.peer_iface}</div>}</>
        }
        if (r.group === 'tunnel') {
          return (
            <span className="small">
              {r.tunnel_type || 'Đường hầm'}{r.vni != null && ` · VNI ${r.vni}`}
              {r.remote && <> → <span className="mono">{r.remote}</span></>}
              {r.parent && <div className="muted">qua {r.parent}</div>}
              {r.options && <div className="muted mono">{r.options}</div>}
            </span>
          )
        }
        if (r.group === 'vlan') return <span className="small">trên <span className="mono">{r.parent}</span></span>
        if (r.group === 'bridge') return r.members.length ? <span className="small mono">{r.members.join(', ')}</span> : <span className="muted">—</span>
        if (r.group === 'bond') return <span className="small"><span className="mono">{r.members.join(' + ')}</span><div className="muted">{r.bond_mode === 'active-backup' ? 'Một dây chạy, một dây dự phòng' : `LACP ${r.lacp ?? 'off'} · ${r.bond_mode ?? '—'}`}</div></span>
        if (r.group === 'internal') return <span className="muted small">Cổng LOCAL của bridge OVS</span>
        return <span className="muted">—</span>
      },
    },
    {
      key: 'ip', label: 'IP / Netmask', sort: (r) => r.ips?.[0] ?? null,
      render: (r) => (r.ips?.length ? r.ips.map((ip) => <div key={ip} className="mono">{ip}</div>) : <span className="muted">—</span>),
    },
    {
      key: 'mode', label: isSwitch ? 'VLAN / chế độ' : 'Vai trò', sort: (r) => r.mode ?? null,
      render: (r) => (
        <span className="small">
          {r.mode ?? <span className="muted">—</span>}
          {r.bridge_vlan?.length > 0 && <div className="muted">VLAN: {r.bridge_vlan.join('; ')}</div>}
          {(r.qos || r.policing) && (
            <div className="dev-tags">
              {r.qos && <span className="badge badge-warning" title={r.qos}>QoS</span>}
              {r.policing && <span className="badge" title="Giới hạn tốc độ vào cổng (ingress policing)">Giới hạn {r.policing.split('/')[0]}</span>}
            </div>
          )}
        </span>
      ),
    },
    {
      key: 'state', label: 'Trạng thái', sort: (r) => ({ up: 0, down: 1, unknown: 2 })[stateKey(r.up)],
      render: (r) => (
        <span className="small nowrap">
          {r.up === true ? <span className="badge badge-success">Lên</span> : r.up === false ? <span className="badge badge-danger">Mất</span> : <span className="muted">{r.state ?? (isLive ? 'Không rõ' : 'Chưa chạy')}</span>}
          {(r.errs > 0 || r.drops > 0) && <div className="text-warn">{[r.errs > 0 && `${r.errs} lỗi`, r.drops > 0 && `${r.drops} gói rơi`].filter(Boolean).join(' · ')}</div>}
        </span>
      ),
    },
    {
      key: 'traffic', label: 'Lưu lượng (Mbps)', sort: (r) => r.mbps ?? null,
      render: (r) => (r.rx_mbps != null || r.tx_mbps != null ? (
        <span className="small nowrap" title="Vào / ra nhìn từ cổng này">
          ↓ {fmtMbps(r.rx_mbps)} · ↑ {fmtMbps(r.tx_mbps)}
          {r.capacity && <div className="muted">dung lượng {r.capacity} Mbps</div>}
        </span>
      ) : r.mbps != null ? <span className="small">{fmtMbps(r.mbps)}</span> : <span className="muted">—</span>),
    },
    { key: 'mac', label: 'MAC', render: (r) => <span className="mono small">{r.mac ?? '—'}</span> },
  ]

  const routeCols = [
    {
      key: 'dest', label: 'Đích', sort: (r) => r.dest,
      render: (r) => <span className="mono">{r.dest}{r.kind !== 'unicast' && <span className="badge badge-danger" style={{ marginLeft: 6 }}>{r.kind}</span>}</span>,
    },
    {
      key: 'via', label: 'Qua (gateway)',
      render: (r) => (r.nexthops?.length
        ? r.nexthops.map((h, i) => <div key={i} className="mono small">{h.via ?? '—'} <span className="muted">dev {h.dev}{h.weight ? ` · weight ${h.weight}` : ''}</span></div>)
        : <span className="mono">{r.via ?? <span className="muted">trực tiếp</span>}</span>),
    },
    { key: 'dev', label: 'Cổng ra', sort: (r) => r.dev ?? null, render: (r) => <span className="mono">{r.dev ?? (r.nexthops?.length ? 'ECMP' : '—')}</span> },
    { key: 'proto', label: 'Nguồn gốc', render: (r) => <span className="small">{PROTO[r.proto] ?? r.proto ?? 'Tĩnh'}{r.src && <div className="muted mono">src {r.src}</div>}</span> },
    { key: 'metric', label: 'Metric', sort: (r) => r.metric, render: (r) => r.metric ?? <span className="muted">—</span> },
  ]
  const ruleCols = [
    { key: 'pref', label: 'Ưu tiên', render: (r) => <span className="mono">{r.pref}</span> },
    { key: 'sel', label: 'Điều kiện', render: (r) => <span className="mono small">{r.selector}</span> },
    { key: 'table', label: 'Tra bảng', render: (r) => <span className="mono">{r.table_label ?? '—'}</span> },
    { key: 'intent', label: 'Intent', render: (r) => ([0, 32766, 32767].includes(r.pref) ? <span className="muted small">mặc định</span> : intentRef(r.intent)) },
  ]
  const haCols = [
    { key: 'router', label: 'Router', render: (r) => <b className="mono">{r.router}</b> },
    { key: 'role', label: 'Vai trò khai báo', render: (r) => (r.switch ? `${r.role === 'master' ? 'Core chính' : 'Core dự phòng'} (${r.switch})` : r.role === 'master' ? 'Router chính' : 'Router dự phòng') },
    { key: 'prio', label: 'Ưu tiên VRRP', render: (r) => <span className="mono">{r.priority}</span> },
    { key: 'vip', label: 'Gateway ảo', render: (r) => (r.holds_vip ? <span className="badge badge-success">Đang giữ</span> : <span className="badge">Chờ</span>) },
  ]
  const actionBadge = (a) => {
    if (!a) return <span className="muted">—</span>
    const cls = ['DROP', 'REJECT'].includes(a) ? 'badge-danger' : a === 'ACCEPT' ? 'badge-success' : ['MASQUERADE', 'SNAT', 'DNAT'].includes(a) ? 'badge-warning' : 'badge-primary'
    return <span className={'badge ' + cls}>{['DROP', 'REJECT', 'ACCEPT', 'MASQUERADE', 'SNAT', 'DNAT', 'RETURN', 'MARK', 'LOG'].includes(a) ? a : `→ ${a}`}</span>
  }
  const service = (r) => (r.proto || r.dport || r.sport
    ? <span className="mono small">{r.proto ?? 'ip'}{r.dport && ` dport ${r.dport}`}{r.sport && ` sport ${r.sport}`}</span>
    : <span className="muted">mọi dịch vụ</span>)
  const fwCols = [
    { key: 'src', label: 'Nguồn', render: (r) => <span className="mono">{r.src ?? 'mọi nơi'}</span> },
    { key: 'dst', label: 'Đích', render: (r) => <span className="mono">{r.dst ?? 'mọi nơi'}</span> },
    { key: 'svc', label: 'Dịch vụ', render: service },
    { key: 'if', label: 'Cổng vào / ra', render: (r) => <span className="mono small">{r.in ?? '*'} → {r.out ?? '*'}</span> },
    { key: 'more', label: 'Điều kiện khác', render: (r) => <span className="small">{r.state && `kết nối ${r.state}`}{r.extra && <div className="mono muted">{r.extra}</div>}{!r.state && !r.extra && <span className="muted">—</span>}</span> },
    { key: 'action', label: 'Hành động', render: (r) => actionBadge(r.action) },
    {
      key: 'intent', label: 'Intent',
      render: (r) => (r.policy != null
        ? <span className="small" title="Chính sách tường lửa vùng (cấu hình nền theo file topo), xem mục Chính sách tường lửa">chính sách #{r.policy}</span>
        : intentRef(r.intent)),
    },
  ]
  const zoneCols = [
    { key: 'zone', label: 'Vùng', render: (z) => <span>{z.label}<div className="muted mono small">{z.zone}</div></span> },
    {
      key: 'dev', label: 'Cổng',
      render: (z) => (z.dev
        ? <span className="mono">{z.dev}</span>
        : <span className="small">WAN {z.wans.map((w) => WAN_WORD[w] ?? w).join(', ') || '—'}</span>),
    },
    { key: 'net', label: 'Dải địa chỉ', render: (z) => <span className="mono">{z.net}{z.gw && <div className="muted small">gateway {z.gw}</div>}</span> },
    { key: 'switch', label: 'Nối tới', render: (z) => (z.switch ? nameWithTech(names, z.switch) : <span className="muted small">{z.kind === 'remote' ? 'qua đường WAN' : '—'}</span>) },
  ]
  const vipCols = [
    { key: 'svc', label: 'Dịch vụ', render: (v) => v.label },
    { key: 'pub', label: 'Địa chỉ công khai', render: (v) => <span className="mono">{v.public.join(', ') || '—'}<div className="muted small">TCP {v.ports.join(', ')}</div></span> },
    {
      key: 'to', label: 'Chuyển tới máy chủ',
      render: (v) => (
        <span>
          {(v.servers ?? [{ ip: v.ip, host: v.host }]).map((x) => <div key={x.ip}><span className="mono">{x.ip}</span>{x.host && <span className="small"> · {nameWithTech(names, x.host)}</span>}</div>)}
          {v.balance && <span className="badge badge-primary">Chia tải xoay vòng</span>}
        </span>
      ),
    },
    { key: 'zone', label: 'Vùng', render: (v) => v.zone_label },
  ]
  const svcCols = [
    { key: 'svc', label: 'Dịch vụ', render: (x) => <span><b>{x.service}</b>{x.hint && <div className="muted small">{x.hint}</div>}</span> },
    { key: 'proto', label: 'Giao thức', render: (x) => x.proto.toUpperCase() },
    { key: 'addr', label: 'Địa chỉ nghe', render: (x) => <span className="mono">{x.addr}:{x.port}</span> },
  ]
  const policyCols = [
    { key: 'id', label: 'ID', render: (p) => <span className="mono">{p.id}</span> },
    { key: 'name', label: 'Tên', render: (p) => p.name },
    { key: 'from', label: 'Từ vùng', render: (p) => p.from.join(', ') },
    { key: 'to', label: 'Tới vùng', render: (p) => p.to.join(', ') },
    { key: 'svc', label: 'Dịch vụ', render: (p) => <span className="small">{p.services.join(', ')}{p.ports && <div className="muted mono">{p.ports}</div>}</span> },
    { key: 'action', label: 'Hành động', render: (p) => (p.action === 'accept' ? <span className="badge badge-success">Cho phép</span> : <span className="badge badge-danger">Chặn</span>) },
    { key: 'nat', label: 'NAT', render: (p) => (p.nat ? <span className="badge badge-warning">NAT</span> : p.vip ? <span className="badge badge-warning">VIP (DNAT)</span> : <span className="muted">—</span>) },
    {
      key: 'hits', label: 'Lượt khớp', sort: (p) => p.hits?.packets ?? null,
      render: (p) => (p.hits
        ? <span className="small">{p.hits.packets.toLocaleString('vi-VN')} gói<div className="muted">{bytesText(p.hits.bytes)}</div></span>
        : <span className="muted">{view?.zone_policy?.counted ? '0' : '—'}</span>),
    },
  ]
  const natCols = [
    { key: 'chain', label: 'Chuỗi', render: (r) => <span className="mono">{r.chain}</span> },
    { key: 'action', label: 'Kiểu', render: (r) => actionBadge(r.action) },
    { key: 'src', label: 'Nguồn', render: (r) => <span className="mono">{r.src ?? 'mọi nơi'}</span> },
    { key: 'dst', label: 'Đích', render: (r) => <span className="mono" title={r.dst?.startsWith('!') ? 'Dấu ! = trừ dải này' : undefined}>{r.dst ?? 'mọi nơi'}</span> },
    { key: 'out', label: 'Cổng ra', render: (r) => <span className="mono">{r.out ?? r.in ?? '*'}</span> },
    { key: 'to', label: 'Đổi thành', render: (r) => <span className="mono">{r.to ?? (r.action === 'MASQUERADE' ? 'IP của cổng ra' : '—')}</span> },
    { key: 'intent', label: 'Intent', render: (r) => intentRef(r.intent) },
  ]
  const arpCols = [
    { key: 'ip', label: 'IP', sort: (e) => e.ip.split('.').map((x) => x.padStart(3, '0')).join('.'), render: (e) => <span className="mono">{e.ip}</span> },
    { key: 'mac', label: 'MAC', render: (e) => <span className="mono small">{e.mac}</span> },
    { key: 'dev', label: 'Cổng', sort: (e) => e.dev, render: (e) => <span className="mono">{e.dev}</span> },
    { key: 'state', label: 'Trạng thái', render: (e) => <span className="small">{e.state || '—'}</span> },
    { key: 'owner', label: 'Thiết bị', sort: (e) => e.owner ?? null, render: (e) => owner(e) },
  ]
  const macCols = [
    { key: 'port', label: 'Cổng', sort: (e) => e.port, render: (e) => <span className="mono">{e.port}</span> },
    { key: 'vlan', label: 'VLAN', sort: (e) => e.vlan, render: (e) => e.vlan || <span className="muted">0</span> },
    { key: 'mac', label: 'MAC', render: (e) => <span className="mono small">{e.mac}</span> },
    { key: 'age', label: 'Tuổi (giây)', sort: (e) => e.age, render: (e) => e.age ?? '—' },
    { key: 'owner', label: 'Thiết bị', sort: (e) => e.owner ?? null, render: (e) => owner(e) },
  ]
  const flowCols = [
    { key: 'table', label: 'Bảng', render: (f) => f.table },
    { key: 'prio', label: 'Ưu tiên', sort: (f) => f.priority, render: (f) => f.priority ?? '—' },
    { key: 'match', label: 'Điều kiện', render: (f) => <span className="mono small">{f.match}</span> },
    { key: 'act', label: 'Hành động', render: (f) => (f.actions === 'drop' ? <span className="badge badge-danger">drop</span> : <span className="mono small">{f.actions}</span>) },
    { key: 'intent', label: 'Intent', render: (f) => intentRef(f.intent) },
  ]

  const needLive = !isLive
    ? <EmptyState title="Mạng này chưa chạy" hint="Cấu hình thật của thiết bị chỉ đọc được khi mạng đang chạy (netlab-agent đang dựng mạng hoặc dựng lỗi — xem Hệ thống › Mạng mô phỏng)." />
    : loading ? <EmptyState title="Đang đọc cấu hình của thiết bị..." />
      : !view ? <EmptyState title="Chưa đọc được thiết bị" hint={error} /> : null
  const byGroup = (items, keyOf, labelOf) => {
    const keys = [...new Set(items.map(keyOf))]
    return keys.map((k) => ({ key: k, label: labelOf(k), rows: items.filter((x) => keyOf(x) === k) }))
  }
  const counts = view ? {
    ports: view.interfaces.length, routes: view.routes.length, policy: view.zone_policy?.policies.length, firewall: view.firewall.length,
    nat: view.nat.length, arp: view.arp.length, mac: view.mac_table.length, flows: view.flows.length,
  } : { ports: rows.length }

  let body
  if (section === 'ports') {
    body = (
      <>
        <div className="toolbar">
          {created.length > 0 && (
            <MenuButton label="Tạo mới qua intent" icon="plus" disabled={!!busy}
              items={[...created, ['Tự viết câu intent khác…', '']]} onPick={openIntent} />
          )}
          {canWrite && (
            <button type="button" className="btn btn-ghost btn-sm" disabled={!editHost}
              title={editHost ? `Đổi VLAN / phân đoạn của ${editHost} qua intent` : 'Chọn một cổng nối tới host. Cổng giữa switch / router là cấu hình nền theo file topo, không sửa bằng intent.'}
              onClick={() => openIntent(`Gán ${editHost} vào VLAN`)}>
              <Icon name="edit" size={15} /> Sửa
            </button>
          )}
          <label className="search">
            <Icon name="search" size={16} />
            <input type="search" placeholder="Tìm cổng, IP, MAC, thiết bị..." aria-label="Tìm cổng" value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
          <select className="input" aria-label="Nhóm theo" value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
            <option value="type">Nhóm theo loại</option>
            <option value="state">Nhóm theo trạng thái</option>
            <option value="none">Không nhóm</option>
          </select>
        </div>
        {isLive && !view && error && <div className="card-body dev-line small text-warn">Chưa đọc được cấu hình thật, bảng chỉ có liên kết theo trạng thái mạng: {error}</div>}
        {isLive && loading ? <EmptyState title="Đang đọc cấu hình của thiết bị..." /> : (
          <GroupTable columns={portCols} groups={portGroups} rowKey={(r) => r.name} selected={selected} onSelect={setSelected}
            emptyTitle={q ? 'Không có cổng nào khớp' : 'Thiết bị không có cổng nào'} emptyHint={q ? `Không tìm thấy "${query}".` : undefined} />
        )}
      </>
    )
  } else if (needLive) {
    body = <div className="card-body">{needLive}</div>
  } else if (section === 'routes') {
    const custom = view.rules.filter((r) => ![0, 32766, 32767].includes(r.pref))
    body = (
      <>
        {view.forwarding !== null && (
          <div className="card-body dev-line">
            Chuyển tiếp gói IPv4: {view.forwarding ? <span className="badge badge-success">Bật</span> : <span className="badge">Tắt</span>}
            <span className="muted small"> — router chỉ chuyển gói giữa các cổng khi bật</span>
          </div>
        )}
        <GroupTable columns={routeCols} rowKey={(r) => `${r.table}|${r.dest}|${r.via}|${r.dev}|${r.metric}`}
          groups={byGroup(view.routes, (r) => r.table_label, (k) => `Bảng định tuyến ${k}`)}
          emptyTitle="Không có tuyến nào" />
        <div className="card-body">
          <h4>Định tuyến theo chính sách (ip rule)</h4>
          <p className="muted small">
            {custom.length
              ? 'Luật xét theo ưu tiên từ nhỏ đến lớn; luật khớp trước quyết định gói tra bảng định tuyến nào. Luật 10000 / 20000 + id là của intent SD-WAN.'
              : 'Chỉ có 3 luật mặc định của Linux: mọi gói tra bảng main.'}
          </p>
        </div>
        {view.rules.length > 0 && <GroupTable columns={ruleCols} rowKey={(r) => `${r.pref}|${r.selector}|${r.table}`} groups={[{ key: null, rows: view.rules }]} />}
      </>
    )
  } else if (section === 'ha') {
    const h = view.ha
    const l3 = h.kind === 'l3core'
    body = (
      <>
        <div className="card-body dev-line">
          {l3 ? <>Gateway ảo của {h.vlans} VLAN (vd. <b className="mono">{h.vip}</b>)</> : <>Gateway ảo <b className="mono">{h.vip}</b></>}
          {' '}· đang giữ: {h.active ? <b className="mono">{h.active}</b> : <span className="text-warn">{l3 ? 'chưa core nào' : 'chưa router nào'}</span>}
          <span className="muted small">
            {' '}— VRRP {h.mode?.vrrp === 'keepalived' ? (l3 ? 'bằng keepalived, một nhóm đồng bộ cho mọi VLAN' : 'bằng keepalived') : l3 ? 'chưa chạy (gateway ảo đặt cố định trên core chính)' : 'chưa chạy (gateway ảo đặt cố định trên router chính)'}
            {' '}· OSPF {h.mode?.ospf === 'bird' ? (l3 ? 'bằng BIRD 2 với router biên trên VLAN gốc' : 'bằng BIRD 2 trên liên kết transit') : l3 ? 'chưa chạy (router biên tới các VLAN bằng tuyến tĩnh)' : 'chưa chạy (router dự phòng dùng tuyến tĩnh)'}
          </span>
        </div>
        <div className="card-body dev-line small muted">
          {l3
            ? 'Máy trong các VLAN phòng ban dùng gateway ảo (.1) trên switch lõi lớp 3; định tuyến liên VLAN và ACL liên VLAN làm ngay tại core, không đi lên router biên. Core chính hỏng thì core dự phòng nhận mọi gateway ảo sau khoảng 3 giây (phiên đang mở phải kết nối lại vì hai core không đồng bộ bảng phiên).'
            : 'Máy trong LAN và các VLAN dùng gateway ảo (.1). Router chính mất kết nối LAN thì router dự phòng nhận gateway ảo sau khoảng 3 giây, đi tiếp qua đường 4G của nó; khi router chính trở lại thì gateway ảo quay về.'}
        </div>
        <GroupTable columns={haCols} rowKey={(r) => r.router} groups={[{ key: null, rows: h.routers }]} emptyTitle="Không đọc được trạng thái" />
        {h.routers.filter((r) => r.ospf).map((r) => (
          <div className="card-body" key={r.router}>
            <h4>Láng giềng OSPF của {r.router}</h4>
            <CodeBlock lines={r.ospf.split('\n')} />
          </div>
        ))}
        {h.errors?.length > 0 && <div className="card-body dev-line small text-warn">{h.errors.join(' · ')}</div>}
      </>
    )
  } else if (section === 'policy') {
    const zp = view.zone_policy
    const ibnRules = view.firewall.filter((r) => r.chain === 'IBN_FW' && r.intent != null)
    body = !zp ? (
      <div className="card-body">
        <EmptyState title="Router này không có tường lửa vùng"
          hint="Chỉ router khai báo vùng an ninh ở cổng phía LAN trong file topo (vd. r6 ở trụ sở: Server Farm, DMZ) mới có chính sách tường lửa." />
      </div>
    ) : (
      <>
        <div className="card-body dev-line small muted">
          Gói đi giữa hai vùng được xét theo các chính sách từ trên xuống, dừng ở chính sách khớp đầu tiên; không chính sách nào khớp thì bị chặn
          (chặn ngầm định, mặc định {zp.default}). Gói trả lời của kết nối đã mở luôn được cho qua. Chính sách là cấu hình nền theo file topo;
          muốn chặn thêm giữa hai máy thì tạo intent chặn, muốn mở thêm giữa hai vùng thì tạo intent cho phép (vd. "Cho phép Khách truy cập Máy in").
        </div>
        <div className="card-body">
          <h4>Vùng an ninh</h4>
          <p className="muted small">
            {zp.local
              ? 'Mỗi SVI (VLAN phòng ban) của switch lõi lớp 3 là một vùng; core chỉ xét lưu lượng giữa các VLAN, lưu lượng ra khỏi các VLAN (lên router biên) cho qua tại core và do tường lửa vùng của router biên xét.'
              : 'Mỗi cổng phía LAN của router là một vùng; chi nhánh (qua SD-WAN) và Internet là hai vùng phía WAN.'}
          </p>
        </div>
        <GroupTable columns={zoneCols} rowKey={(z) => z.zone} groups={[{ key: null, rows: zp.zones }]} />
        {zp.vips.length > 0 && (
          <>
            <div className="card-body">
              <h4>Dịch vụ công bố (VIP)</h4>
              <p className="muted small">Máy ngoài Internet mở kết nối tới IP cổng WAN của router; router đổi đích (DNAT) sang máy chủ trong DMZ.</p>
            </div>
            <GroupTable columns={vipCols} rowKey={(v) => v.service} groups={[{ key: null, rows: zp.vips }]} />
          </>
        )}
        <div className="card-body">
          <h4>Chính sách</h4>
          <p className="muted small">
            {zp.counted ? 'Lượt khớp đếm từ lần dựng router gần nhất (khởi động mạng hoặc cổng router lên lại); chính sách 0 đếm gói bị chặn ngầm định.' : 'Chưa đọc được bộ đếm (xem ghi chú phía trên).'}
          </p>
        </div>
        {ibnRules.length > 0 && (
          <>
            <div className="card-body">
              <h4>Luật của intent cho phép</h4>
              <p className="muted small">Chuỗi IBN_FW, xét trước các chính sách bên dưới: luật cho phép đứng trước, luật chặn của "chỉ cho phép" đứng sau.</p>
            </div>
            <GroupTable columns={fwCols.filter((c) => c.key !== 'if' && c.key !== 'more')} rowKey={(r) => r.raw} groups={[{ key: null, rows: ibnRules }]} />
          </>
        )}
        <GroupTable columns={policyCols} rowKey={(p) => p.id} groups={[{ key: null, rows: zp.policies }]} />
      </>
    )
  } else if (section === 'firewall') {
    const pol = Object.fromEntries(view.chains.map((c) => [`${c.table}:${c.chain}`, c.policy]))
    body = (
      <>
        <div className="card-body dev-line small muted">
          Luật iptables đọc thật trên thiết bị, xét từ trên xuống trong từng chuỗi. Luật ACL của intent nằm trong chuỗi riêng IBN_ACL trên router gateway,
          luật intent cho phép nằm trong chuỗi IBN_FW trên router tường lửa vùng; cả hai mang chú thích ibn&lt;id intent&gt;.
          {view.zone_policy && ' Luật mang chú thích fw<số> là luật của chính sách tường lửa vùng số đó (mục Chính sách tường lửa).'}
        </div>
        <GroupTable columns={fwCols} rowKey={(r) => r.raw}
          groups={byGroup(view.firewall, (r) => `${r.table}:${r.chain}`, (k) => {
            const [t, c] = k.split(':')
            return `${c}${t !== 'filter' ? ` (bảng ${t})` : ''}${pol[k] ? ` — mặc định ${pol[k]}` : ''}`
          })}
          emptyTitle="Không có luật chặn nào"
          emptyHint={`Mọi gói đi qua đều được chuyển tiếp (mặc định ${pol['filter:FORWARD'] ?? 'ACCEPT'}). Luật chặn giữa các phân đoạn chỉ có trên router gateway khi có intent ACL.`} />
      </>
    )
  } else if (section === 'nat') {
    body = (
      <GroupTable columns={natCols} rowKey={(r) => r.raw} groups={[{ key: null, rows: view.nat }]}
        emptyTitle="Không có luật NAT nào"
        emptyHint="Router biên có NAT (MASQUERADE) khi mạng có nút Internet: gói từ LAN của site ra Internet / LTE tới địa chỉ ngoài doanh nghiệp." />
    )
  } else if (section === 'services') {
    body = (
      <>
        <div className="card-body dev-line small muted">Cổng dịch vụ mạng đang mở trên thiết bị (đọc bằng ss trong namespace). DNS / DHCP do dnsmasq chạy theo khai báo trong file topo.</div>
        <GroupTable columns={svcCols} rowKey={(x) => `${x.proto}|${x.addr}|${x.port}`} groups={[{ key: null, rows: view.services ?? [] }]}
          emptyTitle="Không có dịch vụ mạng nào đang chạy"
          emptyHint="Máy chủ DNS / DHCP và router làm DHCP / relay khai báo bằng services=, dhcp= trong file topo; cần cài dnsmasq-base trên máy ảo." />
      </>
    )
  } else if (section === 'arp') {
    body = (
      <GroupTable columns={arpCols} rowKey={(e) => `${e.ip}|${e.dev}`} groups={[{ key: null, rows: view.arp }]}
        emptyTitle="Bảng ARP trống" emptyHint="Thiết bị chưa liên lạc với máy nào (thử ping ở Giám sát › Kiểm tra kết nối)" />
    )
  } else if (section === 'mac') {
    body = (
      <>
        <GroupTable columns={macCols} rowKey={(e) => `${e.port}|${e.vlan}|${e.mac}`}
          groups={[{ key: null, rows: view.mac_table }]}
          emptyTitle="Bảng MAC trống"
          emptyHint="Switch chỉ học MAC khi chuyển gói bằng hành động NORMAL (chế độ tự học hoặc OVS + ONOS). Chế độ OVS + controller mặc định của Mininet không dùng bảng này." />
      </>
    )
  } else if (section === 'flows') {
    const b = view.bridge ?? {}
    body = (
      <>
        <div className="card-body dev-line small">
          Bridge <b className="mono">{b.name ?? nodeId}</b> · fail_mode <span className="mono">{b.fail_mode ?? '—'}</span> · {b.stp_proto ?? 'STP'} {b.stp ? 'bật' : 'tắt'} · giao thức <span className="mono">{b.protocols ?? '—'}</span>
          {' '}· IGMP Snooping {b.igmp_snooping ? 'bật' : 'tắt'} · NetFlow {b.netflow ? <span className="mono">{b.netflow.targets} (engine {b.netflow.engine_id})</span> : 'tắt'}
        </div>
        <GroupTable columns={flowCols} rowKey={(f) => `${f.table}|${f.priority}|${f.match}|${f.actions}`}
          groups={new Set(view.flows.map((f) => f.table)).size > 1 ? byGroup(view.flows, (f) => f.table, (k) => `Bảng flow ${k}`) : [{ key: null, rows: view.flows }]}
          emptyTitle="Không có flow nào" emptyHint="Switch ở chế độ tự học (fail_mode standalone) chuyển gói như switch thường khi không có flow." />
      </>
    )
  } else {
    body = (
      <div className="card-body">
        <p className="small muted" style={{ marginBottom: 8 }}>
          Cấu hình chạy thật đã chuẩn hóa (bỏ bộ đếm, sắp xếp) — cùng định dạng với bản sao lưu.{' '}
          <Link to={`/changes/backups?network=${enc(networkKey)}`}>Các phiên bản đã lưu, so sánh →</Link>
        </p>
        {view.config ? <CodeBlock lines={view.config.trimEnd().split('\n')} /> : <EmptyState title="Chưa đọc được cấu hình" hint={view.notes?.join(' ')} />}
      </div>
    )
  }

  const sections = SECTIONS_OF[kind].filter((s) => (s !== 'policy' || view?.zone_policy) && (s !== 'ha' || view?.ha))
  return (
    <div className="dev-screen">
      <div className="dev-head">
        <button type="button" className="btn btn-ghost btn-sm" onClick={onBack}>
          <Icon name="chevronsLeft" size={15} /> Danh sách thiết bị
        </button>
        <div className="dev-head-title">
          <h2>{title}</h2>
          <span className="muted small mono">{nodeId}</span>
          <span className="badge badge-primary">{role}</span>
          {node.site && <span className="badge">Site {node.site}{node.hub ? ' (trụ sở)' : ''}</span>}
        </div>
        {isLive && (
          <div className="dev-head-actions">
            <span className="muted small">{view ? `Đọc lúc ${new Date(view.time * 1000).toLocaleTimeString('vi-VN')}` : ''}</span>
            <button type="button" className="btn btn-ghost btn-sm" onClick={refresh} disabled={!!busy || loading}>
              <Icon name="refresh" size={15} /> {busy === 'refresh' ? 'Đang đọc...' : 'Đọc lại'}
            </button>
          </div>
        )}
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <PortPanel
          icon={iconOf(node, names)}
          title={title}
          model={kind === 'switch'
            ? (node.wan ? 'Mạng nhà cung cấp mô phỏng · Open vSwitch' : 'Open vSwitch' + (view?.bridge?.protocols && view.bridge.protocols !== 'default' ? ` · ${view.bridge.protocols}` : ''))
            : kind === 'router' ? `Router Linux (namespace Mininet)${view?.label ? ` · ${view.label}` : ''}` : 'Máy Linux (namespace Mininet)'}
          ports={physical.map((r, i) => ({
            key: r.name, no: r.port ?? i + 1, up: r.up,
            tip: `${r.name} → ${nameWithTech(names, r.peer)}: ${r.up === true ? 'lên' : r.up === false ? 'mất' : 'chưa chạy'}`,
          }))}
          selected={selected}
          onSelect={(k) => { setSelected(k); setSection('ports') }}
          summary={(
            <>
              <div><b>{isLive ? upCount : '—'}</b>/{physical.length} cổng lên</div>
              <div className="fp-legend"><span className="fp-key up" />lên <span className="fp-key down" />mất <span className="fp-key" />chưa chạy</div>
            </>
          )}
        />
      </div>

      {(view?.notes?.length > 0 || (error && view)) && (
        <div className="card dev-notes" role="status">
          {error && view && <p>Lần đọc lại vừa rồi lỗi: {error}</p>}
          {view?.notes?.map((n) => <p key={n}>{n}</p>)}
        </div>
      )}

      <div className="dev-layout">
        <nav className="card dev-nav" aria-label="Mục của thiết bị">
          {sections.map((s) => (
            <button key={s} type="button" className={section === s ? 'active' : undefined} aria-current={section === s ? 'page' : undefined} onClick={() => setSection(s)}>
              <Icon name={SECTIONS[s].icon} size={16} />
              <span>{SECTIONS[s].label}</span>
              {counts[s] != null && <span className="count">{counts[s]}</span>}
            </button>
          ))}
        </nav>
        <div className="card dev-main">
          <div className="card-head card-body">
            <h2>{SECTIONS[section].label}</h2>
          </div>
          {body}
          <div className="table-note small">
            Chỉ đọc. Thay đổi cấu hình đi qua intent (xem trước → kiểm tra → phiên bản → kiểm chứng); sửa thẳng trên thiết bị sẽ bị
            Assurance đổi lại hoặc bị sao lưu cấu hình báo &quot;đổi ngoài hệ thống&quot;.
          </div>
        </div>
      </div>
    </div>
  )
}
