import { liveDataLinks } from '../../../api/useLive'
import { nameWithTech } from '../../../utils/devices'
import { fmtNum } from '../../../utils/format'
import { Table } from '../../sdwan/SdwanTable'

// Thanh phần trăm đang dùng; từ 80 % là cần chú ý, từ 95 % là gần đầy
function Use({ mbps, cap }) {
  if (!cap) return <span className="muted">Không đặt trần</span>
  const pct = (100 * mbps) / cap
  const state = pct >= 95 ? ['status-bad', 'gần đầy'] : pct >= 80 ? ['status-warn', 'cần chú ý'] : ['', '']
  return (
    <div className="rate-use">
      <div className={'meter ' + state[0]}><div className="meter-fill" style={{ width: `${Math.min(100, Math.max(pct, pct > 0 ? 0.5 : 0))}%` }} /></div>
      <span className="num">{fmtNum(pct)} %{state[1] && ` · ${state[1]}`}</span>
    </div>
  )
}

// Mức cao nhất đã lưu của một liên kết
const peakOf = (stats, l) => stats?.links[[l.source, l.target].sort().join('|')]?.peak

// Tab Đường truyền: mức dùng của từng đường WAN và từng đường nối giữa các switch
export default function LinkRates({ v, stats, spanText, ports, maxMbps }) {
  const type = Object.fromEntries(v.liveData.nodes.map((n) => [n.id, n]))
  const seen = (l) => !v.nodeIn || v.nodeIn(l.source) || v.nodeIn(l.target)
  const links = liveDataLinks(v.liveData).filter((l) => l.rx_mbps != null && seen(l))
  const used = (l) => (peakOf(stats, l) ?? 0) / (l.capacity ?? 1)
  const byUse = (a, b) => used(b) - used(a)
  const wan = links.filter((l) => l.capacity).sort(byUse)
  const up = links.filter((l) => type[l.source]?.type === 'switch' && type[l.target]?.type === 'switch').sort(byUse)
  const queued = (l) => ports.find((p) => p.port === l.iface || p.port === l.iface2)
  return (
    <>
      <div className="card">
        <div className="card-head"><div><h2>Đường WAN</h2><p>So với băng thông khai báo của đường, tính theo chiều đang dùng nhiều hơn.</p></div></div>
        <Table columns={['Chi nhánh', 'Đường', 'Băng thông', 'Gửi đi (Mbps)', 'Nhận về (Mbps)', 'Đang dùng', `Cao nhất ${spanText}`]} empty="Không có đường WAN nào trong phạm vi đang xem">
          {wan.map((l) => (
            <tr key={l.source + l.target}>
              <td>{v.nodeSites[l.source] ?? '—'} <span className="mono small muted">{l.source}</span></td>
              <td>{v.names.get(l.target)?.title ?? l.target}</td>
              <td className="num">{l.capacity} Mbps</td>
              <td className="num">{fmtNum(l.node_iface ? l.tx_mbps : l.rx_mbps)}</td>
              <td className="num">{fmtNum(l.node_iface ? l.rx_mbps : l.tx_mbps)}</td>
              <td><Use mbps={Math.max(l.rx_mbps, l.tx_mbps)} cap={l.capacity} /></td>
              <td className="num">{peakOf(stats, l) == null ? '—' : `${fmtNum(peakOf(stats, l))} Mbps`}</td>
            </tr>
          ))}
        </Table>
      </div>
      <div className="card">
        <div className="card-head"><div><h2>Đường nối giữa các switch</h2><p>Mạng mô phỏng không đặt trần cho dây trong LAN. Chỉ cổng đang chia hàng đợi ưu tiên mới có trần{maxMbps ? ` ${maxMbps} Mbps` : ''}, và chỉ tính ở chiều lên của cổng đó.</p></div></div>
        <Table columns={['Đầu A', 'Đầu B', 'A sang B (Mbps)', 'B sang A (Mbps)', 'Đang dùng', `Cao nhất ${spanText}`]} empty="Không có đường nối nào trong phạm vi đang xem">
          {up.map((l) => {
            const port = queued(l)
            return (
              <tr key={l.iface}>
                <td>{nameWithTech(v.names, l.source)}</td>
                <td>{nameWithTech(v.names, l.target)}</td>
                <td className="num">{fmtNum(l.tx_mbps)}</td>
                <td className="num">{fmtNum(l.rx_mbps)}</td>
                <td><Use mbps={port?.port === l.iface ? l.tx_mbps : l.rx_mbps} cap={port && maxMbps} /></td>
                <td className="num">{peakOf(stats, l) == null ? '—' : `${fmtNum(peakOf(stats, l))} Mbps`}</td>
              </tr>
            )
          })}
        </Table>
      </div>
    </>
  )
}
