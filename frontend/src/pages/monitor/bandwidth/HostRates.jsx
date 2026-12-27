import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import EmptyState from '../../../components/ui/EmptyState'
import TablePage from '../../../components/ui/TablePage'
import { getHostRates } from '../../../api/nms'
import { netLink } from '../../../config/site'
import { nameWithTech } from '../../../utils/devices'
import { fmtNum, fmtTime } from '../../../utils/format'
import RateChart, { RateLegend } from './RateChart'
import { LIVE_MS, hostRates } from './useRates'
import { PRIORITY } from './priority'

// Intent QoS đang áp dụng của từng máy
function qosOf(intents) {
  const out = {}
  for (const i of intents) if (i.enabled && i.type === 'qos') for (const h of i.params.hosts) out[h] = { id: i.id, ...i.params }
  return out
}

// Tab Từng máy: biểu đồ gửi / nhận của máy đang chọn và bảng mọi máy trong phạm vi đang xem
export default function HostRates({ v, minutes, stats, spanText, history, picked, onPick }) {
  const [auto, setAuto] = useState(null)
  const [old, setOld] = useState(null)
  const [error, setError] = useState('')
  const now = hostRates(v.liveData)
  const qos = qosOf(v.intents)
  const hosts = Object.keys(now).filter((h) => !v.nodeIn || v.nodeIn(h))
  const peak = (h) => Math.max(stats?.hosts[h]?.peak_up ?? 0, stats?.hosts[h]?.peak_down ?? 0)
  const sorted = [...hosts].sort((a, b) => !!qos[b] - !!qos[a] || peak(b) - peak(a) || a.localeCompare(b, 'vi', { numeric: true }))
  if (!hosts.includes(auto) && stats && sorted.length) setAuto(sorted[0])
  const host = [picked, auto, sorted[0]].find((h) => hosts.includes(h))
  const limit = qos[host]?.rate ?? null

  useEffect(() => {
    if (!minutes || !host) return undefined
    let alive = true
    const load = () => getHostRates(v.key, host, minutes).then((d) => { if (alive) { setOld(d); setError('') } }, (e) => alive && setError(e.message))
    load()
    const t = setInterval(load, 30000)
    return () => { alive = false; clearInterval(t) }
  }, [v.key, host, minutes])

  if (!host) return <div className="card"><EmptyState title="Không có máy nào trong phạm vi đang xem" /></div>
  const stored = old?.host === host && old.minutes === minutes ? old : null
  const points = minutes ? (stored?.points ?? []).map(([t, up, down]) => ({ t: t * 1000, up, down })) : history.filter((r) => r.rates[host]).map((r) => ({ t: r.t, ...r.rates[host] }))
  const last = history[history.length - 1]?.t ?? 0
  const [from, to] = minutes ? [(stored?.from ?? 0) * 1000, (stored?.to ?? 1) * 1000] : [last - LIVE_MS, last]
  return (
    <>
      <div className="card">
        <div className="card-head">
          <div>
            <h2>{nameWithTech(v.names, host)}</h2>
            <p>{minutes ? `Mẫu lưu mỗi 30 giây${stored?.merged > 1 ? `, mỗi điểm là trung bình ${stored.merged} mẫu` : ''}` : 'Đọc bộ đếm cổng switch khoảng 2 giây một lần, tính từ lúc mở trang'}. Đơn vị Mbps.</p>
          </div>
          <select className="input rate-pick" aria-label="Chọn máy" value={host} onChange={(e) => onPick(e.target.value)}>
            {[...hosts].sort((a, b) => a.localeCompare(b, 'vi', { numeric: true })).map((h) => <option key={h} value={h}>{nameWithTech(v.names, h)}</option>)}
          </select>
        </div>
        <div className="card-body">
          <RateLegend end={points[points.length - 1]} limit={limit} />
          {error && <div className="msg msg-error">{error}</div>}
          {points.length > 1
            ? <RateChart points={points} from={from} to={to} limit={limit} label={`Tốc độ của ${host}`} />
            : <EmptyState title={minutes && !stored ? 'Đang tải...' : 'Chưa đủ số đo'} hint={minutes ? 'Mẫu lưu lượng được lưu khi chức năng AI dự báo hoặc mô phỏng đang bật.' : 'Chờ vài giây để có ít nhất hai lần đọc.'} />}
          {points.length > 1 && (
            <details className="health-table-view">
              <summary>Xem dạng bảng</summary>
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Thời điểm</th><th>Máy gửi (Mbps)</th><th>Máy nhận (Mbps)</th></tr></thead>
                <tbody>{[...points].reverse().slice(0, 120).map((p) => <tr key={p.t}><td>{fmtTime(p.t)}</td><td className="num">{fmtNum(p.up)}</td><td className="num">{fmtNum(p.down)}</td></tr>)}</tbody>
              </table></div>
            </details>
          )}
        </div>
      </div>
      <div className="rate-table"><TablePage
        bare
        columns={['Máy', 'Đang gửi (Mbps)', 'Đang nhận (Mbps)', 'Mức trần', 'Ưu tiên', `Cao nhất ${spanText}: gửi / nhận`]}
        rows={sorted.map((h) => [
          <button key="h" type="button" className="link-btn" aria-pressed={h === host} onClick={() => onPick(h)}>{nameWithTech(v.names, h)}</button>,
          <span key="u" className="num">{fmtNum(now[h].up)}</span>,
          <span key="d" className="num">{fmtNum(now[h].down)}</span>,
          qos[h]?.rate ? <span key="r">{qos[h].rate} Mbps <Link className="small" to={netLink('/policy/intents', v.netParam)}>#{qos[h].id}</Link></span> : <span key="r" className="muted">Không đặt</span>,
          qos[h]?.priority ? <span key="p" className={'badge ' + PRIORITY[qos[h].priority].badge}>{PRIORITY[qos[h].priority].label}</span> : <span key="p" className="muted">Thường</span>,
          stats?.hosts[h] ? <span key="m" className="num">{fmtNum(stats.hosts[h].peak_up)} / {fmtNum(stats.hosts[h].peak_down)}</span> : <span key="m" className="muted">—</span>,
        ])}
        emptyTitle="Không có máy nào"
        note={<p>Mức cao nhất tính trên các mẫu trung bình 30 giây, nên một đợt truyền ngắn sẽ hiện thấp hơn tốc độ thật; muốn thấy đúng thì xem ở chế độ Trực tiếp. Bấm tên máy để xem biểu đồ.</p>}
      /></div>
    </>
  )
}
