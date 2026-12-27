import { useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import LabFrame, { ErrorList, StatGrid, StateBadge } from '../../../components/network/LabFrame'
import NetworkGate from '../../../components/network/NetworkGate'
import { getRouting, usePoll } from '../../../api/lab'
import { useNetworkView } from '../../../data/useNetworkView'
import { nameWithTech } from '../../../utils/devices'

const KIND = { ce: 'Router biên', core: 'Switch lõi lớp 3', pe: 'Router nhà mạng (PE)', isp: 'Internet', fabric: 'Spine / VTEP (VXLAN Fabric)' }
const PROTO = { BGP: 'eBGP', BFD: 'BFD', OSPF: 'OSPF', Static: 'Tuyến tĩnh', Kernel: 'Bảng định tuyến', Direct: 'Dải nối trực tiếp', Device: 'Cổng' }

// Phiên của một giao thức có đang chạy tốt không
const protoOk = (p) => p.state === 'up' && (p.proto !== 'BGP' || p.info.startsWith('Established'))

// Chi tiết định tuyến động của một router: giao thức, phiên BFD, tuyến BIRD đưa vào bảng định tuyến
function NodeDetail({ node, names }) {
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>{nameWithTech(names, node.node)}</h2>
          <p>{KIND[node.kind] ?? node.kind} · BIRD 2 · {node.kernel_routes.length} tuyến đưa vào bảng định tuyến (metric 32, thắng tuyến tĩnh dự phòng metric 1000)</p>
        </div>
      </div>
      <div className="table-wrap">
        <table className="table">
          <thead><tr><th>Giao thức</th><th>Tên</th><th>Trạng thái</th><th>Từ lúc</th><th>Chi tiết</th></tr></thead>
          <tbody>
            {node.protocols.filter((p) => !['Device', 'Direct'].includes(p.proto)).map((p) => (
              <tr key={p.name}>
                <td>{PROTO[p.proto] ?? p.proto}</td>
                <td className="mono small">{p.name}</td>
                <td><StateBadge ok={protoOk(p)} warn={p.state === 'start'}>{p.proto === 'BGP' ? (p.info.split(' ')[0] || p.state) : p.state}</StateBadge></td>
                <td className="small nowrap">{p.since}</td>
                <td className="small">{p.proto === 'BGP' ? p.info.split(' ').slice(1).join(' ') : p.info}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card-body">
        <h3 className="small">Phiên BFD</h3>
        {node.bfd.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Láng giềng</th><th>Cổng</th><th>Trạng thái</th><th>Từ lúc</th><th>Chu kỳ</th><th>Báo hỏng sau</th></tr></thead>
              <tbody>
                {node.bfd.map((s) => (
                  <tr key={`${s.peer}-${s.dev}`}>
                    <td className="mono small">{s.peer}</td>
                    <td className="mono small">{s.dev}</td>
                    <td><StateBadge ok={s.state === 'Up'} warn={s.state === 'Init'}>{s.state}</StateBadge></td>
                    <td className="small nowrap">{s.since}</td>
                    <td className="small">{s.interval * 1000} ms</td>
                    <td className="small">{s.timeout * 1000} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted small">Chưa có phiên BFD.</p>
        )}
        <h3 className="small mt">Tuyến BIRD đưa vào bảng định tuyến</h3>
        {node.kernel_routes.length ? <pre className="code" style={{ maxHeight: 240 }}>{node.kernel_routes.join('\n')}</pre> : <p className="muted small">Chưa có tuyến nào.</p>}
      </div>
    </div>
  )
}

// Màn hình định tuyến động: bảng router và chi tiết router đang chọn
function RoutingView({ data, names, nodeIn }) {
  const nodes = data.nodes.filter((n) => !nodeIn || nodeIn(n.node) || !['ce', 'core', 'fabric'].includes(n.kind))
  const [pick, setPick] = useState(null)
  const sel = nodes.find((n) => n.node === pick) ?? nodes[0]
  const sum = (k) => nodes.reduce((a, n) => a + n[k], 0)
  const routes = nodes.reduce((a, n) => a + n.kernel_routes.length, 0)
  const info = data.info ?? {}
  const bfdMs = info.bfd_ms ?? 300
  const bfdMult = info.bfd_mult ?? 3
  return (
    <>
      <ErrorList errors={info.errors} />
      <StatGrid stats={[
        ['Nút chạy BIRD', nodes.length, nodes.some((n) => n.kind === 'fabric') ? 'router biên, nhà mạng, Internet, spine / VTEP' : 'router biên, nhà mạng, Internet'],
        ['Phiên BFD đang lên', `${sum('bfd_up')}/${sum('bfd_total')}`, `${bfdMs} ms × ${bfdMult} → báo hỏng sau ${(bfdMs * bfdMult) / 1000} giây (chưa tính lưu lượng có intent)`],
        ['Phiên eBGP Established', `${sum('bgp_up')}/${sum('bgp_total')}`, 'router biên ↔ nhà mạng ↔ Internet'],
        ['Tuyến BIRD trong bảng định tuyến', routes],
      ]} />
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Định tuyến động</h2>
            <p>
              Đường hầm SD-WAN dùng tuyến tĩnh theo dõi BFD (đứt hẳn đường thì lưu lượng đổi sang đường còn sống trong khoảng 1 giây, kể cả lưu lượng có intent SD-WAN; đường xấu nhưng chưa đứt thì chờ vòng đo SLA); router biên trao đổi tuyến với nhà mạng bằng eBGP; cặp router trụ sở dùng OSPF trên liên kết transit.
              {nodes.some((n) => n.kind === 'core') && ' Switch lõi lớp 3 của trụ sở chạy OSPF với router biên trên VLAN gốc, quảng bá dải các VLAN phòng ban.'}
              {nodes.some((n) => n.kind === 'fabric') && ' VXLAN Fabric chạy OSPF + BFD giữa spine và VTEP, mỗi VTEP quảng bá loopback của nó: đứt một dây spine – VTEP thì các VTEP khác chuyển sang spine còn lại (tuyến tĩnh metric 1000 chỉ dùng khi BIRD không chạy).'}
            </p>
          </div>
        </div>
        {nodes.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Thiết bị</th><th>Vai trò</th><th>eBGP</th><th>BFD</th><th>OSPF</th><th>Tuyến BIRD</th><th /></tr></thead>
              <tbody>
                {nodes.map((n) => {
                  const ospf = n.protocols.find((p) => p.proto === 'OSPF')
                  return (
                    <tr key={n.node}>
                      <td>{nameWithTech(names, n.node)}</td>
                      <td>{KIND[n.kind] ?? n.kind}</td>
                      <td>{n.bgp_total ? <StateBadge ok={n.bgp_up === n.bgp_total} warn={n.bgp_up > 0}>{n.bgp_up}/{n.bgp_total}</StateBadge> : '—'}</td>
                      <td>{n.bfd_total ? <StateBadge ok={n.bfd_up === n.bfd_total} warn={n.bfd_up > 0}>{n.bfd_up}/{n.bfd_total}</StateBadge> : '—'}</td>
                      <td>{ospf ? <StateBadge ok={ospf.state === 'up' && ospf.info.includes('Running')} warn={ospf.state === 'up'}>{ospf.info || ospf.state}</StateBadge> : '—'}</td>
                      <td className="num">{n.kernel_routes.length}</td>
                      <td className="row-actions">
                        <button type="button" className="btn btn-ghost btn-sm" disabled={sel?.node === n.node} onClick={() => setPick(n.node)}>
                          {sel?.node === n.node ? 'Đang xem' : 'Xem'}
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState title="Chưa có nút nào chạy BIRD" hint="Xem lỗi ở trên (máy ảo cần gói bird2)." />
        )}
      </div>
      {sel && <NodeDetail node={sel} names={names} />}
      <p className="small muted">Tự cập nhật mỗi 10 giây. Thử: tắt một đường WAN ở SD-WAN › Đường WAN rồi xem phiên BFD và eBGP của đường đó chuyển Down.</p>
    </>
  )
}

// Trang Hạ tầng › Định tuyến động
export default function RoutingPage() {
  const v = useNetworkView()
  const [state, reload] = usePoll(getRouting, v.ready && !!v.liveData, 10000)
  if (!v.ready) return <NetworkGate view={v} />
  return (
    <LabFrame v={v} state={state} reload={reload} what="Định tuyến động">
      {state.data && <RoutingView data={state.data} names={v.names} nodeIn={v.nodeIn} />}
    </LabFrame>
  )
}
