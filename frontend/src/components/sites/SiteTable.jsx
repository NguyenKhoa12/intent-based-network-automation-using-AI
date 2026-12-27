import GroupTable from '../ui/GroupTable'
import { byCountry, HEALTH_STATUS, SITE_STATUS, WAN_STATE, wanSample } from '../../utils/sites'
import '../../styles/sites.css'

// Các viên trạng thái đường WAN của chi nhánh
function WanPills({ site, running }) {
  if (!site.wan?.length) return <span className="muted">—</span>
  return (
    <span className="wan-pills">
      {site.wan.map((w) => {
        const state = running ? w.state : 'unknown'
        return (
          <span key={w.wan} className={'wan-pill ' + state} title={`${w.label}: ${WAN_STATE[state]?.label} · ${wanSample(w)}${w.capacity ? ` · ${w.capacity} Mbps` : ''}`}>
            {w.label}
          </span>
        )
      })}
    </span>
  )
}

// Tên chi nhánh kèm đèn trạng thái
export function SiteName({ s, compact = false }) {
  const st = SITE_STATUS[s.status] ?? SITE_STATUS.off
  return (
    <span className="site-name">
      <span className={st.led} title={st.label} />
      <span>
        <b>{s.code}</b> · {s.name}
        <div className="muted small">{(compact ? [s.city, s.kind_label] : [s.city]).filter(Boolean).join(' · ')}</div>
      </span>
    </span>
  )
}

// Bảng danh sách chi nhánh
export default function SiteTable({ sites, running, compact = false, onOpen }) {
  const ratio = (s) => (s.devices?.total ? (s.devices.up ?? s.devices.total) / s.devices.total : null)
  const columns = [
    { key: 'site', label: 'Chi nhánh', sort: (s) => s.code, render: (s) => <SiteName s={s} compact={compact} /> },
    ...(compact ? [] : [
      { key: 'kind', label: 'Vai trò', sort: (s) => s.role || s.kind_label, render: (s) => <span className="small">{s.role || s.kind_label}</span> },
      { key: 'lan', label: 'Kiến trúc LAN', sort: (s) => s.lan_model, render: (s) => <span className="small">{s.lan_model || '—'}</span> },
    ]),
    {
      key: 'dev', label: 'Thiết bị', sort: ratio,
      render: (s) => {
        const d = s.devices ?? {}
        return (
          <span className="num">
            {running && d.up != null ? `${d.up}/${d.total}` : d.total}
            {running && d.down?.length > 0 && <div className="small text-danger">{d.down.length} mất</div>}
          </span>
        )
      },
    },
    { key: 'wan', label: 'Đường WAN', render: (s) => <WanPills site={s} running={running} /> },
    {
      key: 'al', label: 'Cảnh báo', sort: (s) => s.alerts?.open ?? 0,
      render: (s) => {
        const a = s.alerts ?? {}
        if (!a.open) return <span className="muted">—</span>
        return (
          <span className="nowrap">
            {a.critical > 0 && <span className="badge badge-danger">{a.critical} mức cao</span>}{' '}
            {a.warning > 0 && <span className="badge badge-warning">{a.warning} trung bình</span>}
            {!a.critical && !a.warning && <span className="badge">{a.open}</span>}
          </span>
        )
      },
    },
    {
      key: 'h', label: 'Sức khỏe', sort: (s) => s.health?.score ?? null,
      render: (s) => (s.health?.score != null
        ? <span className={'num ' + (HEALTH_STATUS[s.health.status]?.cls ?? '')}>{Math.round(s.health.score)}/100</span>
        : <span className="muted">—</span>),
    },
    ...(compact ? [] : [{ key: 'in', label: 'Intent', sort: (s) => s.intents, render: (s) => <span className="num">{s.intents || '—'}</span> }]),
    {
      key: 'st', label: 'Trạng thái', sort: (s) => ['down', 'warn', 'up', 'off'].indexOf(s.status),
      render: (s) => (
        <span title={s.issues?.join('\n') || undefined}>
          <span className={'badge nowrap ' + (SITE_STATUS[s.status]?.badge ?? '')}>{s.status_label}</span>
          {s.issues?.length > 0 && <div className="muted small">{s.issues[0]}{s.issues.length > 1 ? ` (+${s.issues.length - 1})` : ''}</div>}
        </span>
      ),
    },
    ...(compact || !sites.some((s) => s.contact) ? [] : [{ key: 'ct', label: 'Phụ trách', render: (s) => <span className="small">{s.contact || <span className="muted">—</span>}</span> }]),
  ]
  return (
    <GroupTable
      columns={columns}
      groups={byCountry(sites)}
      rowKey={(s) => s.code}
      onSelect={(k) => k && onOpen?.(k)}
      emptyTitle="Chưa có chi nhánh"
      emptyHint="Mạng doanh nghiệp cần router biên SD-WAN khai báo site trong file topo (addHost(..., sdwan=..., site=...))."
    />
  )
}
