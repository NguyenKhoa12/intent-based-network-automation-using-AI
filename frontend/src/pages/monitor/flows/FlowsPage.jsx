import { useCallback, useEffect, useState } from 'react'
import NetworkGate from '../../../components/network/NetworkGate'
import TablePage from '../../../components/ui/TablePage'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { getNetflow } from '../../../api/nms'
import { useNetworkView } from '../../../data/useNetworkView'
import { fmtAgo, fmtBytes, fmtNum } from '../../../utils/format'

const SCOPED_LIMIT = 5000
const DSCP_BADGE = { EF: 'badge-danger', AF41: 'badge-warning', CS3: 'badge-warning', AF31: 'badge-primary', CS1: '' }

// Một đầu của luồng: IP, tên thiết bị và cổng
function End({ ip, node, label, port, proto }) {
  return (
    <span>
      <span className="mono">{ip}{proto !== 1 && port ? `:${port}` : ''}</span>
      {node && <div className="muted small">{node}{label ? ` · ${label}` : ''}</div>}
    </span>
  )
}

// Giám sát › Luồng lưu lượng: NetFlow v5 từ các switch Open vSwitch, gom theo 5-tuple
function FlowsView({ networkKey, isRunning, nodeIn }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [app, setApp] = useState('')
  const scoped = !!nodeIn

  const load = useCallback((fresh = false) => {
    if (!isRunning) return
    getNetflow(networkKey, fresh, scoped ? SCOPED_LIMIT : 200).then((d) => { setData(d); setError('') }, (e) => setError(e.message))
  }, [networkKey, isRunning, scoped])
  useEffect(() => {
    load()
    const t = setInterval(() => load(), 15000)
    return () => clearInterval(t)
  }, [load])

  const flows = (data?.flows ?? []).filter((f) => !nodeIn || nodeIn(f.src_node) || nodeIn(f.dst_node))
  const shown = flows.filter((f) => !app || (f.app ?? 'other') === app)
  const whole = !scoped && data?.total_flows != null && data.total_bytes != null
  const total = whole ? data.total_bytes : flows.reduce((n, f) => n + f.bytes, 0)
  const count = whole ? data.total_flows : flows.length
  const apps = {}
  for (const f of flows) {
    const k = f.app ?? 'other'
    apps[k] = apps[k] ?? { key: k, label: f.app_label ?? 'Khác', bytes: 0, flows: 0 }
    apps[k].bytes += f.bytes
    apps[k].flows += 1
  }
  const appList = whole && data.apps
    ? data.apps.map((a) => ({ ...a, key: a.app ?? 'other' }))
    : Object.values(apps).sort((a, b) => b.bytes - a.bytes)
  const minutes = data ? Math.round(data.window / 60) : 10
  const stats = [
    ['Luồng', data ? fmtNum(count) : '—', count > flows.length ? `Trong ${minutes} phút gần nhất · bảng liệt kê ${flows.length} luồng nhiều byte nhất` : `Trong ${minutes} phút gần nhất`],
    ['Lưu lượng', data ? fmtBytes(total) : '—', scoped ? 'Tổng byte các luồng của chi nhánh đang chọn' : 'Tổng byte mọi luồng'],
    ['Switch xuất NetFlow', data ? data.exporters : '—', data?.collector ? `Bộ thu ${data.collector}` : ''],
    ['Bản ghi đã nhận', data ? fmtNum(data.received) : '—', 'Từ lúc mạng dựng'],
  ]
  const top = (
    <>
      <div className="stat-grid">
        {stats.map(([label, value, hint]) => (
          <div className="card stat-card" key={label}>
            <div><div className="stat-label">{label}</div><div className="stat-value">{value}</div>{hint && <div className="muted small">{hint}</div>}</div>
          </div>
        ))}
      </div>
      {(error || data?.error) && <div className="msg msg-error" style={{ marginBottom: 12 }}>{error || data.error}</div>}
      {appList.length > 0 && (
        <div className="card" style={{ marginBottom: 12 }}>
          <div className="card-head"><div><h2>Lưu lượng theo ứng dụng</h2><p>Đoán theo giao thức và cổng dịch vụ{whole ? ', tính trên mọi luồng' : ''}.</p></div></div>
          <div className="table-wrap"><table className="table">
            <thead><tr><th>Ứng dụng</th><th>Luồng</th><th>Lưu lượng</th><th style={{ width: '40%' }}>Tỷ lệ</th></tr></thead>
            <tbody>
              {appList.map((a) => (
                <tr key={a.key}>
                  <td>{a.label}</td><td>{fmtNum(a.flows)}</td><td className="nowrap">{fmtBytes(a.bytes)}</td>
                  <td><div className="meter"><div className="meter-fill" style={{ width: `${total ? Math.max(1, (100 * a.bytes) / total) : 0}%` }} /></div></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </div>
      )}
    </>
  )
  return (
    <TablePage
      top={top}
      columns={['Nguồn', 'Đích', 'Giao thức', 'Ứng dụng', 'DSCP', 'Gói', 'Lưu lượng', 'Qua switch', 'Lần cuối']}
      rows={shown.map((f) => [
        <End key="s" ip={f.src} node={f.src_node} label={f.src_label} port={f.sport} proto={f.proto} />,
        <End key="d" ip={f.dst} node={f.dst_node} label={f.dst_label} port={f.dport} proto={f.proto} />,
        f.proto_name,
        f.app_label ?? <span key="a" className="muted">Khác</span>,
        <span key="q" className={'badge ' + (DSCP_BADGE[f.dscp_name] ?? '')}>{f.dscp_name}</span>,
        fmtNum(f.packets),
        <span key="b" className="nowrap">{fmtBytes(f.bytes)}</span>,
        <span key="w" className="small mono">{f.switches.join(', ')}</span>,
        <span key="t" className="small nowrap">{fmtAgo(f.last * 1000)}</span>,
      ])}
      filters={
        <select className="input" aria-label="Lọc ứng dụng" value={app} onChange={(e) => setApp(e.target.value)}>
          <option value="">Mọi ứng dụng</option>
          {appList.map((a) => <option key={a.key} value={a.key}>{a.label}</option>)}
        </select>
      }
      extraActions={<button type="button" className="btn btn-ghost" onClick={() => { load(true); toast('Đang đọc lại luồng...') }}><Icon name="refresh" size={16} /> Đọc lại</button>}
      emptyTitle={!isRunning ? 'Mạng này chưa chạy' : data ? 'Chưa có luồng nào' : error ? 'Không đọc được NetFlow' : 'Đang tải...'}
      emptyHint={isRunning && data ? 'Switch gửi bản ghi khi luồng kết thúc hoặc mỗi 30 giây với luồng còn chạy: chạy ping / iperf ở Kiểm tra kết nối rồi chờ khoảng nửa phút.' : undefined}
      note={<p>Mỗi switch Open vSwitch xuất NetFlow v5 về bộ thu trong netlab-agent. Một luồng là một bộ (IP nguồn, IP đích, giao thức, cổng nguồn, cổng đích); luồng đi qua nhiều switch lấy số đo lớn nhất. DSCP là dấu ưu tiên router biên đánh ở cổng LAN (EF thoại, AF41 họp video, AF31 ERP, CS1 sao lưu). Ứng dụng đoán theo giao thức và cổng dịch vụ.</p>}
    />
  )
}

// Trang Luồng lưu lượng
export default function FlowsPage() {
  const v = useNetworkView()
  if (!v.ready) return <NetworkGate view={v} />
  return <FlowsView key={v.key} networkKey={v.key} isRunning={v.isRunning} nodeIn={v.nodeIn} />
}
