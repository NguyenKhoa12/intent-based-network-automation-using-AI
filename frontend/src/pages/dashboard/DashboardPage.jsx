import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import EmptyState from '../../components/ui/EmptyState'
import WanMap from './WanMap'
import { useStore } from '../../data/store'
import { useScope } from '../../data/scope'
import { listAudit } from '../../api/intents'
import { ALERT_SEVERITY, listAlerts, severityCounts } from '../../api/nms'
import { liveDataLinks, useLive } from '../../api/useLive'
import { fmtAgo, fmtClock } from '../../utils/format'
import SiteOverview from '../../components/sites/SiteOverview'
import '../../styles/sites.css'

const LED = { up: 'dot dot-up', warn: 'dot dot-warn', down: 'dot dot-down', off: 'dot' }

// Trang tổng quan (toàn doanh nghiệp hoặc một chi nhánh)
export default function DashboardPage() {
  const scope = useScope()
  if (scope.code) {
    return (
      <div className="page">
        <SiteOverview code={scope.code} />
      </div>
    )
  }
  return <Enterprise scope={scope} />
}

// Tổng quan toàn doanh nghiệp: chi nhánh, WAN, cảnh báo, thay đổi gần đây
function Enterprise({ scope }) {
  const navigate = useNavigate()
  const live = useLive()
  const summary = useStore((s) => s.alertSummary)
  const [openAlerts, setOpenAlerts] = useState([])
  const [audit, setAudit] = useState(null)
  const data = scope.data
  const sites = data?.sites ?? []
  const t = data?.total

  const lastAlert = summary?.last?.id
  useEffect(() => {
    let alive = true
    listAlerts({ status: 'active', limit: 6 })
      .then((d) => alive && setOpenAlerts(d.items))
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [lastAlert, summary?.open])

  useEffect(() => {
    let alive = true
    listAudit({ limit: 6 })
      .then((d) => alive && setAudit({ items: d.items.map((a) => ({ id: a.id, time: a.time * 1000, user: a.username, action: a.action, detail: a.detail })), error: '' }))
      .catch((e) => alive && setAudit({ items: [], error: e.message }))
    return () => {
      alive = false
    }
  }, [])
  const logs = audit?.items ?? []

  const running = live?.running === true
  const links = liveDataLinks(live).filter((l) => scope.nodeIn(l.source) || scope.nodeIn(l.target))
  const down = links.filter((l) => l.up === false)
  const busiest = [...links].sort((a, b) => (b.mbps ?? 0) - (a.mbps ?? 0)).filter((l) => l.mbps > 0).slice(0, 5)
  const openSite = (code) => navigate(`/network/sites?code=${encodeURIComponent(code)}`)

  const openCount = summary?.open ?? 0
  const live2 = data?.running
  const sum = (k) => sites.reduce((n, s) => n + (k(s) ?? 0), 0)
  const devTotal = sum((s) => s.devices?.total)
  const devUp = sum((s) => s.devices?.up)
  const wanTotal = sum((s) => s.wan?.length)
  const wanUp = sum((s) => s.wan?.filter((w) => ['up', 'degraded'].includes(w.state)).length)
  const wanBad = sum((s) => s.wan?.filter((w) => w.state === 'degraded').length)
  const nUp = sites.filter((s) => s.status === 'up').length
  const nWarn = sites.filter((s) => s.status === 'warn').length
  const nDown = sites.filter((s) => s.status === 'down').length
  const stats = [
    {
      label: 'Chi nhánh hoạt động tốt',
      value: live2 ? `${nUp}/${sites.length}` : sites.length,
      to: '/network/sites',
      led: !live2 ? 'off' : nDown ? 'down' : nWarn ? 'warn' : 'up',
      meta: live2 ? `${nWarn} cần chú ý · ${nDown} mất kết nối` : 'Chưa chạy mạng',
    },
    {
      label: 'Thiết bị hoạt động',
      value: live2 ? `${devUp}/${devTotal}` : devTotal,
      to: '/network/devices',
      led: !live2 ? 'off' : devUp < devTotal ? 'warn' : 'up',
      meta: running ? `${live.label ?? live.name} · ${down.length ? `${down.length} liên kết mất` : 'mọi liên kết lên'}` : 'Theo sơ đồ (file topo)',
    },
    {
      label: 'Đường WAN đang lên',
      value: live2 ? `${wanUp}/${wanTotal}` : wanTotal,
      to: '/sdwan/links',
      led: !live2 ? 'off' : wanUp < wanTotal ? 'down' : wanBad ? 'warn' : 'up',
      meta: live2 ? (wanBad ? `${wanBad} đường kém (mất gói cao)` : `MPLS · Internet · LTE/4G của ${sites.length} chi nhánh`) : 'Chưa đo',
    },
    {
      label: 'Cảnh báo chưa xử lý',
      value: openCount,
      to: '/monitor/alerts',
      led: summary?.critical ? 'down' : openCount ? 'warn' : 'up',
      meta: summary ? severityCounts(summary) : '',
    },
  ]

  return (
    <div className="page">
      <div className="stat-grid">
        {stats.map((s) => (
          <Link className="card stat-card" key={s.label} to={s.to} style={{ color: 'inherit', textDecoration: 'none' }}>
            <div className="stat-label"><span className={LED[s.led]} />{s.label}</div>
            <div className="stat-value">{s.value}</div>
            {s.meta && <div className="stat-meta">{s.meta}</div>}
          </Link>
        ))}
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <div>
            <h2>{data?.org?.name ?? 'Mạng doanh nghiệp'} — bản đồ WAN</h2>
            <p>
              {sites.length} chi nhánh nối nhau qua MPLS, Internet và LTE/4G
              {data?.measured ? ' · số đo SLA của vòng SD-WAN' : ''} · bấm một chi nhánh để xem chi tiết
            </p>
          </div>
          <Link to="/network/sites" className="small">Mọi chi nhánh</Link>
        </div>
        {sites.length ? (
          <div className="card-body" style={{ paddingBottom: 0 }}>
            <WanMap sites={sites} running={live2} onOpen={openSite} />
          </div>
        ) : (
          <EmptyState title={data ? 'Chưa có chi nhánh' : 'Đang tải...'} hint={data?.reason ?? data?.error} />
        )}
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-head"><h2>Cảnh báo mới</h2><Link to="/monitor/alerts" className="small">Xem tất cả</Link></div>
          {openAlerts.length ? (
            <ul className="feed">
              {openAlerts.slice(0, 6).map((a) => (
                <li key={a.id}>
                  <span className="feed-time">{fmtClock(a.time * 1000)}</span>
                  <div className="feed-body">
                    <span className={'badge ' + (ALERT_SEVERITY[a.severity]?.badge ?? '')}>{ALERT_SEVERITY[a.severity]?.label}</span> {a.message}
                    <div className="muted">
                      {a.site ? `${a.site} · ` : ''}{fmtAgo(a.time * 1000)}{a.status === 'ack' ? ` · ${a.assignee || a.ack_by} đang xử lý` : ''}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState title="Không có cảnh báo chưa xử lý" />
          )}
        </div>

        <div className="card">
          <div className="card-head"><div><h2>Liên kết bận nhất</h2><p>Lưu lượng hiện tại (cập nhật mỗi 2 giây)</p></div></div>
          {busiest.length ? (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Liên kết</th><th>Chi nhánh</th><th>Cổng</th><th>Mbps</th></tr></thead>
                <tbody>
                  {busiest.map((l) => (
                    <tr key={l.source + l.target + (l.iface ?? '')}>
                      <td>{l.source} ↔ {l.target}</td>
                      <td className="small">{scope.nodeSites[l.source] ?? scope.nodeSites[l.target] ?? '—'}</td>
                      <td className="mono">{l.iface ?? '—'}</td>
                      <td className="num">{l.mbps.toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState title="Chưa có lưu lượng" hint={running ? 'Thử chạy pingall hoặc iperf ở Giám sát › Kiểm tra kết nối' : undefined} />
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h2>Hoạt động gần đây</h2><Link to="/admin/audit" className="small">Xem nhật ký</Link></div>
        {logs.length ? (
          <ul className="feed">
            {logs.slice(0, 6).map((l) => (
              <li key={l.id}>
                <span className="feed-time">{fmtClock(l.time)}</span>
                <div className="feed-body">
                  <div>{l.action}</div>
                  <div className="muted">{l.user}{l.detail ? ` · ${l.detail}` : ''}</div>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState title={!audit ? 'Đang tải...' : audit.error ? 'Chưa đọc được nhật ký' : 'Chưa có hoạt động nào'} hint={audit?.error || undefined} />
        )}
      </div>

      {t && t.alerts_shared > 0 && (
        <p className="small muted">{t.alerts_shared} cảnh báo của cả mạng (không gắn chi nhánh nào) — xem ở Giám sát › Cảnh báo.</p>
      )}
    </div>
  )
}
