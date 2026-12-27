import { Fragment, useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import EmptyState from '../ui/EmptyState'
import Icon from '../ui/Icon'
import TypePill from '../ui/TypePill'
import { getSite } from '../../api/sites'
import { ALERT_SEVERITY, severityCounts } from '../../api/nms'
import { useCan } from '../../auth/useCan'
import { useScope } from '../../data/scope'
import { fmtAgo, fmtClock, fmtNum } from '../../utils/format'
import { deviceMix, HEALTH_LABELS, HEALTH_STATUS, SITE_STATUS, siteWhere, WAN_STATE, wanSample } from '../../utils/sites'
import SiteProfileModal from './SiteProfileModal'
import '../../styles/sites.css'

const POLL = 10000
const ROLE = { router: 'Router biên', gateway: 'Router gateway', spine: 'Spine', vtep: 'VTEP', switch: 'Switch', host: 'Máy' }

// Tổng quan một chi nhánh: thiết bị, WAN, cảnh báo, intent
export default function SiteOverview({ code }) {
  const [d, setD] = useState(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(false)
  const canWrite = useCan('config.write')
  const scope = useScope()
  const navigate = useNavigate()

  const load = useCallback(() => getSite(code).then((r) => { setD(r); setError('') }, (e) => setError(e.message)), [code])
  useEffect(() => {
    load()
    const t = setInterval(load, POLL)
    return () => clearInterval(t)
  }, [load])

  if (error && d?.site?.code !== code) return <div className="card"><EmptyState title={`Không mở được chi nhánh ${code}`} hint={error} /></div>
  if (!d || d.site.code !== code) return <div className="card"><EmptyState title="Đang tải..." /></div>
  const s = d.site
  const st = SITE_STATUS[s.status] ?? SITE_STATUS.off
  const running = d.running
  const go = (path) => {
    scope.setScope(code)
    navigate(path)
  }
  const wansUp = s.wan.filter((w) => ['up', 'degraded'].includes(w.state)).length
  const badWan = s.wan.filter((w) => ['down', 'degraded'].includes(w.state))
  const crit = d.health_detail?.criteria ?? []
  const stats = [
    {
      label: 'Thiết bị hoạt động', led: !running ? 'off' : s.devices.down.length ? 'warn' : 'up',
      value: running && s.devices.up != null ? `${s.devices.up}/${s.devices.total}` : s.devices.total, meta: deviceMix(s.devices),
    },
    {
      label: 'Đường WAN đang lên', led: !running ? 'off' : wansUp === 0 && s.wan.length ? 'down' : badWan.length ? 'warn' : 'up',
      value: running ? `${wansUp}/${s.wan.length}` : s.wan.length,
      meta: badWan.length ? badWan.map((w) => `${w.label} ${WAN_STATE[w.state].label.toLowerCase()}`).join(' · ') : s.wan.map((w) => w.label).join(' · '),
    },
    {
      label: 'Cảnh báo chưa xử lý', led: s.alerts.critical ? 'down' : s.alerts.open ? 'warn' : 'up',
      value: s.alerts.open, meta: severityCounts(s.alerts),
    },
    {
      label: 'Sức khỏe chi nhánh', led: !s.health ? 'off' : s.health.status === 'good' ? 'up' : s.health.status === 'warn' ? 'warn' : 'down',
      value: s.health?.score != null ? `${Math.round(s.health.score)}/100` : '—',
      meta: s.health ? HEALTH_STATUS[s.health.status]?.label : running ? 'Chưa có lần đo nào' : 'Chưa chạy mạng',
    },
  ]
  const LED = { up: 'dot dot-up', warn: 'dot dot-warn', down: 'dot dot-down', off: 'dot' }
  const info = [
    ['Mã site', <span key="c" className="mono">{s.code}</span>],
    ['Loại site', s.kind_label],
    ['Vai trò', s.role || '—'],
    ['Kiến trúc LAN', s.lan_model || '—'],
    ['Thành phố · quốc gia', siteWhere(s) || '—'],
    ['Địa chỉ', s.address || '—'],
    ['Người phụ trách', s.contact || '—'],
    ['Điện thoại', s.phone || '—'],
    ['Email', s.email || '—'],
    ['Dải LAN · gateway', <span key="l" className="mono">{s.lan} · {s.gw}</span>],
    ...(s.zones?.length ? [['Vùng an ninh (sau tường lửa)', (
      <span key="z">{s.zones.map((z) => <div key={z.zone}>{z.label} <span className="mono">{z.net} · {z.gw}</span></div>)}</span>
    )]] : []),
    ['Router biên', <span key="r" className="mono">{s.router}</span>],
  ]

  return (
    <>
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="site-head">
          <div className="site-head-main">
            <h2>
              <span className={st.led} title={st.label} />
              {s.code} · {s.name}
              <span className={'badge ' + st.badge}>{s.status_label}</span>
              {s.hub && <span className="badge badge-primary" title="Hub SD-WAN: chính sách chọn đường giữa chi nhánh và trụ sở">Hub SD-WAN</span>}
            </h2>
            <p>{[s.role || s.kind_label, siteWhere(s), s.lan_model && `kiến trúc LAN ${s.lan_model}`].filter(Boolean).join(' · ')}</p>
            {s.issues.length > 0 && (
              <ul className="site-issues">
                {s.issues.map((x) => <li key={x}><Icon name="alertTriangle" size={14} /> {x}</li>)}
              </ul>
            )}
            {s.note && <p className="small muted">{s.note}</p>}
          </div>
          {canWrite && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(true)}>
              <Icon name="edit" size={14} /> Sửa hồ sơ
            </button>
          )}
        </div>
        <div className="site-links">
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => go('/monitor/topology')}><Icon name="topology" size={14} /> Sơ đồ chi nhánh</button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => go('/network/devices')}><Icon name="servers" size={14} /> Thiết bị</button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => go('/monitor/alerts')}><Icon name="bell" size={14} /> Cảnh báo</button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => go('/policy/intents')}><Icon name="intents" size={14} /> Intent</button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => go('/sdwan/overview')}><Icon name="sdwan" size={14} /> SD-WAN</button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => go('/monitor/health')}><Icon name="pulse" size={14} /> Sức khỏe</button>
        </div>
      </div>

      <div className="stat-grid">
        {stats.map((x) => (
          <div className="card stat-card" key={x.label}>
            <div className="stat-label"><span className={LED[x.led]} />{x.label}</div>
            <div className="stat-value">{x.value}</div>
            {x.meta && <div className="stat-meta">{x.meta}</div>}
          </div>
        ))}
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-head"><div><h2>Đường WAN</h2><p>Router biên {s.router}: mỗi đường một nhà cung cấp, số đo SLA gần nhất của vòng SD-WAN</p></div></div>
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Đường</th><th>Băng thông</th><th>Số đo gần nhất</th><th>Lưu lượng</th><th>Trạng thái</th></tr></thead>
              <tbody>
                {s.wan.map((w) => {
                  const state = running ? w.state : 'unknown'
                  return (
                    <tr key={w.wan}>
                      <td><b>{w.label}</b></td>
                      <td className="num">{w.capacity ? `${w.capacity} Mbps` : '—'}</td>
                      <td className="small">{running ? wanSample(w) : '—'}{w.last?.shaping?.impaired && <div className="muted">đang giả lập đường kém</div>}</td>
                      <td className="num">{w.mbps != null ? `${fmtNum(w.mbps)} Mbps` : '—'}</td>
                      <td><span className={'badge ' + (WAN_STATE[state]?.badge ?? '')}>{WAN_STATE[state]?.label}</span></td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
        <div className="card">
          <div className="card-head"><div><h2>Thông tin chi nhánh</h2><p>Hồ sơ sửa được; dải LAN, router biên theo sơ đồ mạng</p></div></div>
          <div className="card-body">
            <dl className="kv">
              {info.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>)}
            </dl>
          </div>
        </div>
      </div>

      {crit.length > 0 && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-head">
            <div><h2>Sức khỏe theo tiêu chí</h2><p>Chỉ tính thiết bị, liên kết, cặp đo, switch, intent và đường SD-WAN của chi nhánh này · đo lúc {fmtClock(d.health_time * 1000)}</p></div>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => go('/monitor/health')}>Xem xu hướng</button>
          </div>
          <div className="site-crit">
            {crit.map((c) => {
              const [label, unit] = HEALTH_LABELS[c.key] ?? [c.key, '']
              const hs = HEALTH_STATUS[c.status] ?? HEALTH_STATUS.na
              return (
                <div key={c.key} title={c.detail}>
                  <div className="crit-label">{label}</div>
                  <div className={'crit-value ' + hs.cls}>{c.value != null ? `${fmtNum(c.value)} ${unit}` : '—'}</div>
                </div>
              )
            })}
          </div>
        </div>
      )}

      <div className="grid-2">
        <div className="card">
          <div className="card-head"><h2>Cảnh báo đang mở</h2><button type="button" className="link-btn small" onClick={() => go('/monitor/alerts')}>Xem tất cả</button></div>
          {d.alert_list.length ? (
            <ul className="feed">
              {d.alert_list.slice(0, 8).map((a) => (
                <li key={a.id}>
                  <span className="feed-time">{fmtClock(a.time * 1000)}</span>
                  <div className="feed-body">
                    <span className={'badge ' + (ALERT_SEVERITY[a.severity]?.badge ?? '')}>{ALERT_SEVERITY[a.severity]?.label}</span> {a.message}
                    <div className="muted">{fmtAgo(a.time * 1000)}{a.device ? ` · ${a.device}` : a.link ? ` · ${a.link.replace('|', '–')}` : ''}</div>
                  </div>
                </li>
              ))}
            </ul>
          ) : <EmptyState title="Không có cảnh báo chưa xử lý" />}
        </div>
        <div className="card">
          <div className="card-head"><h2>Intent liên quan</h2><button type="button" className="link-btn small" onClick={() => go('/policy/intents')}>Mở danh sách intent</button></div>
          {d.intent_list.length ? (
            <ul className="feed">
              {d.intent_list.map((i) => (
                <li key={i.id}>
                  <span className="feed-time">#{i.id}</span>
                  <div className="feed-body">
                    <div>{i.summary} <TypePill type={i.type} params={i.params} />{!i.enabled && <span className="badge" style={{ marginLeft: 4 }}>Đang tắt</span>}</div>
                    <div className="muted">{i.text}{i.sites.length > 1 && ` · cùng chạm tới ${i.sites.filter((c) => c !== code).join(', ').replace('*', 'phần dùng chung')}`}</div>
                  </div>
                </li>
              ))}
            </ul>
          ) : <EmptyState title="Chưa có intent nào chạm tới chi nhánh này" hint="Tạo intent ở Intent & chính sách › Tạo intent, ví dụ: Chặn h13 truy cập h14" />}
        </div>
      </div>

      <div className="card">
        <div className="card-head"><div><h2>Thiết bị của chi nhánh</h2><p>Tự gán theo sơ đồ: các thiết bị nối tới router biên {s.router} mà không qua mạng nhà cung cấp</p></div></div>
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Thiết bị</th><th>Loại</th><th>Địa chỉ IP</th><th>Trạng thái</th><th /></tr></thead>
            <tbody>
              {d.device_list.map((n) => (
                <tr key={n.id}>
                  <td><b>{n.label}</b>{n.label !== n.id && <div className="muted small mono">{n.id}</div>}</td>
                  <td className="small">{ROLE[n.role] ?? ROLE[n.type] ?? n.type}</td>
                  <td className="mono small">{n.ip ?? '—'}</td>
                  <td className="nowrap">{n.up == null ? <span className="muted">Chưa chạy</span> : n.up ? <><span className="dot dot-up" />Hoạt động</> : <><span className="dot dot-down" />Mất liên kết</>}</td>
                  <td>
                    <button type="button" className="icon-btn" title="Mở màn hình thiết bị" aria-label={`Mở ${n.id}`} onClick={() => go(`/network/devices?device=${encodeURIComponent(n.id)}`)}>
                      <Icon name="logs" size={16} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {editing && <SiteProfileModal site={s} countries={d.countries} onClose={() => setEditing(false)} onSaved={(r) => setD(r)} />}
    </>
  )
}
