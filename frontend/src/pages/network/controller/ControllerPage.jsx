import { useCallback, useEffect, useMemo, useState } from 'react'
import CodeBlock from '../../../components/ui/CodeBlock'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import { getSdnView } from '../../../api/control'
import { intentFlows, nameWithTech } from '../../../utils/devices'
import NetworkGate, { LabLink } from '../../../components/network/NetworkGate'
import { useNetworkView } from '../../../data/useNetworkView'

const REFRESH_MS = 5000
const MODE_LABEL = { bridge: 'switch tự học', ovs: 'OVS + controller ngoài', onos: 'OVS + ONOS' }
const OWNER = {
  intent: ['Intent', 'badge-primary'],
  base: ['Flow nền', 'badge-success'],
  onos: ['ONOS tự cài', ''],
}
const APPS = [
  ['openflow', 'OpenFlow', true, 'switch nối ONOS qua OpenFlow 1.3'],
  ['hostprovider', 'Host Provider', true, 'ONOS học vị trí host từ gói ARP'],
  ['lldpprovider', 'LLDP Provider', true, 'ONOS dò liên kết giữa các switch'],
  ['fwd', 'Reactive Forwarding', false, 'PHẢI TẮT: tự cài flow theo MAC, phá cách ly VLAN'],
]

const LOOPBACK = ['127.0.0.1', 'localhost', '::1', '[::1]']
const VM_HOST = import.meta.env.VITE_VM_HOST

// Đổi địa chỉ localhost của ONOS thành địa chỉ máy ảo
function browserUrl(url) {
  try {
    const u = new URL(url)
    if (LOOPBACK.includes(u.hostname)) {
      const host = VM_HOST && !LOOPBACK.includes(VM_HOST) ? VM_HOST : window.location.hostname
      if (host) u.hostname = host
    }
    return u.toString()
  } catch {
    return url
  }
}

// Dữ liệu ONOS của mạng đang chạy, hỏi lại mỗi REFRESH_MS khi tab đang mở
function useSdnView(enabled) {
  const [state, setState] = useState({ data: null, error: null })
  const load = useCallback(
    () =>
      getSdnView()
        .then((data) => setState({ data, error: null }))
        .catch((e) => setState((s) => ({ data: s.data, error: e.message }))),
    [],
  )
  useEffect(() => {
    if (!enabled) return undefined
    load()
    const t = setInterval(load, REFRESH_MS)
    return () => clearInterval(t)
  }, [enabled, load])
  return [enabled ? state : { data: null, error: null }, load]
}

// Tổng quan ONOS: switch, liên kết, host, flow
function OnosOverview({ data, names }) {
  const up = data.devices.filter((d) => d.available).length
  const count = (o) => data.flows.filter((f) => f.owner === o).length
  const ui = browserUrl(data.ui)
  const stats = [
    ['Switch nối ONOS', `${up}/${data.devices.length}`],
    ['Liên kết ONOS thấy', data.links],
    ['Host ONOS học được', data.hosts.length],
    ['Luật của intent', count('intent')],
  ]
  return (
    <>
      <div className="stat-grid">
        {stats.map(([label, value]) => (
          <div className="card stat-card" key={label}>
            <div><div className="stat-label">{label}</div><div className="stat-value">{value}</div></div>
          </div>
        ))}
      </div>
      <div className="grid-2">
        <div className="card">
          <div className="card-head"><div><h2>ONOS</h2><p>SDN controller của mạng đang chạy · {count('base')} flow nền · {count('onos')} flow ONOS tự cài</p></div></div>
          <div className="card-body">
            <dl className="kv">
              {APPS.map(([k, label, want, why]) => {
                const on = !!data.apps[k]
                const good = on === want
                return (
                  <div key={k} style={{ display: 'contents' }}>
                    <dt>{label}</dt>
                    <dd>
                      <span className={'badge ' + (good ? 'badge-success' : 'badge-danger')}>{on ? 'Đang bật' : 'Đang tắt'}</span>{' '}
                      <span className="muted small">{why}</span>
                    </dd>
                  </div>
                )
              })}
              <dt>REST API</dt><dd className="mono small">{data.url}</dd>
            </dl>
            <p className="small muted mt">Giao diện web của ONOS (tài khoản ONOS, không phải mật khẩu máy ảo):</p>
            <CodeBlock lines={[ui]} />
            <a className="btn btn-ghost btn-sm mt" href={ui} target="_blank" rel="noreferrer"><Icon name="controller" size={14} /> Mở giao diện ONOS</a>
          </div>
        </div>
        <div className="card">
          <div className="card-head"><div><h2>Switch trên ONOS</h2><p>Mã thiết bị ONOS = &quot;of:&quot; + DPID của switch</p></div></div>
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Switch</th><th>Mã thiết bị</th><th>Trạng thái</th><th>Flow</th></tr></thead>
              <tbody>
                {data.devices.map((d) => (
                  <tr key={d.id}>
                    <td>{nameWithTech(names, d.switch)}</td>
                    <td className="mono small">{d.id}</td>
                    <td>
                      {d.available ? <span className="badge badge-success">Đã nối</span> : <span className="badge badge-danger">Chưa nối</span>}
                      {d.protocol && <span className="muted small"> {d.protocol}</span>}
                    </td>
                    <td className="num">{d.flows}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </>
  )
}

// Bảng flow ONOS lọc theo switch và nguồn
function FlowTable({ data, names, intents }) {
  const [sw, setSw] = useState('')
  const [owner, setOwner] = useState('intent+base')
  const text = useMemo(() => new Map(intents.map((i) => [i.id, i.text])), [intents])
  const shown = data.flows.filter((f) => (!sw || f.switch === sw) && (owner === 'all' || owner.split('+').includes(f.owner)))
  return (
    <div className="card">
      <div className="card-head">
        <div><h2>Flow trên switch (đọc từ ONOS)</h2><p>Luật chặn của intent N thuộc app org.netlab.ibn.N; flow nền NORMAL + ARP thuộc org.netlab.ibn.</p></div>
        <div className="inline-fields">
          <select className="input" style={{ width: 'auto' }} aria-label="Lọc theo switch" value={sw} onChange={(e) => setSw(e.target.value)}>
            <option value="">Mọi switch</option>
            {data.devices.map((d) => <option key={d.id} value={d.switch}>{nameWithTech(names, d.switch)}</option>)}
          </select>
          <select className="input" style={{ width: 'auto' }} aria-label="Lọc theo nguồn" value={owner} onChange={(e) => setOwner(e.target.value)}>
            <option value="intent+base">Của hệ thống (intent + flow nền)</option>
            <option value="intent">Chỉ luật của intent</option>
            <option value="all">Tất cả (kể cả flow ONOS tự cài)</option>
          </select>
        </div>
      </div>
      {shown.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>Switch</th><th>Thuộc</th><th>Ưu tiên</th><th>Khớp</th><th>Hành động</th><th>Trạng thái</th><th>Gói</th></tr>
            </thead>
            <tbody>
              {shown.map((f) => {
                const [label, cls] = OWNER[f.owner]
                return (
                  <tr key={f.device + f.id}>
                    <td>{nameWithTech(names, f.switch)}</td>
                    <td title={f.app}>
                      <span className={'badge ' + cls}>{f.owner === 'intent' ? `${label} #${f.intent}` : label}</span>
                      {f.owner === 'intent' && text.get(f.intent) && <div className="muted small">{text.get(f.intent)}</div>}
                    </td>
                    <td className="num">{f.priority}</td>
                    <td className="mono small">{f.match}</td>
                    <td className="mono small">{f.actions}</td>
                    <td><span className={'badge ' + (f.state === 'ADDED' ? 'badge-success' : 'badge-warning')}>{f.state}</span></td>
                    <td className="num">{f.packets ?? '—'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState title="Không có flow nào" hint={owner === 'intent' ? 'Luật của intent được cài khi có intent chặn truy cập (ở switch biên của host nguồn).' : undefined} />
      )}
    </div>
  )
}

// Bảng host ONOS học được
function HostTable({ data }) {
  return (
    <div className="card">
      <div className="card-head"><div><h2>Host ONOS học được</h2><p>Từ bản sao gói ARP flow nền gửi về ONOS; host chưa gửi gói nào thì chưa có ở đây.</p></div></div>
      {data.hosts.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>MAC</th><th>IP</th><th>Vị trí (switch/cổng)</th></tr></thead>
            <tbody>
              {data.hosts.map((h) => (
                <tr key={h.mac}><td className="mono small">{h.mac}</td><td className="mono small">{h.ips.join(', ') || '—'}</td><td className="mono small">{h.location}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState title="ONOS chưa học được host nào" hint="Chạy pingall ở Giám sát › Kiểm tra kết nối để các host gửi gói" />
      )}
    </div>
  )
}

// Màn hình controller: ONOS hoặc flow suy ra cho switch thường
function ControllerView({ live, intents, names, fallback, labLink }) {
  const onos = live?.switch === 'onos'
  const [{ data, error }, reload] = useSdnView(onos)
  const plain = live ? live.nodes.filter((n) => n.type === 'switch' && !(onos && n.sdn === 'onos')).map((n) => n.id) : []
  const derived = plain.map((sw) => ({ sw, flows: intentFlows(intents, sw) })).filter((x) => x.flows.length)

  return (
    <div className="page">
      {!live && (
        <div className="card">
          <EmptyState title="Mạng chưa chạy" hint="SDN controller ONOS chỉ có dữ liệu khi mạng mô phỏng đang chạy (netlab-agent đang dựng mạng hoặc dựng lỗi — xem Hệ thống › Mạng mô phỏng).">
            {labLink}
          </EmptyState>
        </div>
      )}
      {fallback && (
        <div className="msg msg-error" role="alert">
          <b>Không kết nối được SDN controller ONOS lúc dựng mạng:</b> các switch SDN đang chạy chế độ dự phòng như switch thường
          (luật của intent cài thẳng lên switch). Bật ONOS trong máy ảo (<span className="mono">sudo docker start onos</span>) rồi khởi động lại mạng:{' '}
          <span className="mono">sudo systemctl restart netlab-agent</span>. Chi tiết: {fallback}
        </div>
      )}
      {live && !onos && (
        <div className="card">
          <div className="card-head">
            <div>
              <h2>Mạng đang chạy không dùng SDN controller</h2>
              <p>Chế độ hiện tại: {MODE_LABEL[live.switch] ?? live.switch ?? 'không rõ'}. Switch nối ONOS theo khai báo sdn=&quot;onos&quot; trong file topo: khai báo rồi khởi động lại mạng (<span className="mono">sudo systemctl restart netlab-agent</span>) để luật của intent đi qua ONOS.</p>
            </div>
          </div>
        </div>
      )}
      {onos && error && !data && (
        <div className="card">
          <div className="card-head"><div><h2>Không đọc được ONOS</h2><p>{error}</p></div><button type="button" className="btn btn-sm" onClick={reload}>Thử lại</button></div>
        </div>
      )}
      {onos && !data && !error && <EmptyState title="Đang đọc ONOS..." />}
      {onos && data && (
        <>
          {error && <p className="small" style={{ color: 'var(--danger)' }}>Lần đọc gần nhất lỗi: {error} (đang hiện dữ liệu cũ)</p>}
          <OnosOverview data={data} names={names} />
          <FlowTable data={data} names={names} intents={intents} />
          <HostTable data={data} />
          <p className="small muted">Tự cập nhật mỗi {REFRESH_MS / 1000} giây.</p>
        </>
      )}

      {live && derived.length > 0 && (
        <div className="card">
          <div className="card-head"><div><h2>Flow của intent trên switch tự học</h2><p>Lệnh ovs-ofctl hệ thống đã chạy khi áp dụng intent{onos ? ' (switch không nối ONOS của mạng hỗn hợp)' : ''}.</p></div></div>
          <div className="card-body">
            <CodeBlock lines={derived.flatMap((x) => [`# ${nameWithTech(names, x.sw)}`, ...x.flows.flatMap((f) => [`#   ${f.intent}`, f.line])])} />
          </div>
        </div>
      )}
    </div>
  )
}

// Trang Controller
export default function ControllerPage() {
  const v = useNetworkView()
  if (!v.ready) return <NetworkGate view={v} />
  return (
    <ControllerView live={v.liveData} intents={v.intents} names={v.names} fallback={v.onosFallback}
      labLink={v.manage ? <LabLink netParam={v.netParam} /> : null} />
  )
}
