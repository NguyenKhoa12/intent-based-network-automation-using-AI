import EmptyState from '../../../components/ui/EmptyState'
import { fmtTime, networkTitle } from '../../../utils/format'
import { APP_LABELS as APP, linkLabel } from '../../../utils/sdwan'
import { linkStatus, sec } from '../sdwanFormat'
import { PathCell, Table } from '../SdwanTable'

// Tổng quan SD-WAN: đường lên, SLA đạt, đường đang dùng
export default function SdwanOverview({ data, scope, policies, sitesIn, allLinks, linkIn }) {
  const active = policies.filter((p) => p.enabled)
  const linksUp = allLinks.filter((l) => linkStatus(l, l.hub).dot === 'dot-up').length
  const paths = active.flatMap((p) => p.paths ?? [])
  const slaOk = paths.filter((p) => p.sla.ok).length
  const order = Object.fromEntries(data.sites.map((s, i) => [s.site, i]))
  const links = [...new Map(paths.filter((p) => linkIn(p.site)).map((p) => [p.site, p])).values()]
    .sort((a, b) => (a.site.includes('~') - b.site.includes('~')) || ((order[a.a] ?? 99) - (order[b.a] ?? 99)) || ((order[a.b] ?? 99) - (order[b.b] ?? 99)))

  return (
    <>
      <div className="stat-grid">
        <div className="card stat-card"><div><div className="stat-label">Site</div><div className="stat-value">{sitesIn.length}</div>{scope.codes && <div className="stat-meta">{scope.label}</div>}</div></div>
        <div className="card stat-card"><div><div className="stat-label">Đường WAN hoạt động</div><div className="stat-value">{linksUp}/{allLinks.length}</div></div></div>
        <div className="card stat-card"><div><div className="stat-label">Chính sách đang bật</div><div className="stat-value">{active.length}</div></div></div>
        <div className="card stat-card"><div><div className="stat-label">Đường đang dùng đạt SLA</div><div className="stat-value">{slaOk}/{paths.length}</div></div></div>
      </div>

      <div className="card">
        <div className="card-head">
          <div>
            <h2>Đường đi hiện tại theo chính sách</h2>
            <p>
              {networkTitle(data.network_label)} · đo SLA mỗi {data.settings.interval} giây ({data.settings.probes} gói/đường)
              {data.last_measure ? `, lần gần nhất ${fmtTime(sec(data.last_measure))}` : ''} · tự chuyển đường {data.settings.auto_fix ? 'đang bật' : 'đang tắt'}.
            </p>
          </div>
        </div>
        {active.length ? (
          <Table columns={['Cặp site', ...active.map((p) => `#${p.id} ${APP[p.params.app] ?? p.params.app}`)]} empty="Chính sách chưa có đường nào trên lần chạy này">
            {links.map((l) => (
              <tr key={l.site}>
                <td className="nowrap"><b>{l.label ?? linkLabel(l.site, data.hub)}</b>{l.site.includes('~') && <div className="muted small">đi thẳng giữa hai chi nhánh</div>}</td>
                {active.map((p) => <td key={p.id}><PathCell path={(p.paths ?? []).find((x) => x.site === l.site)} /></td>)}
              </tr>
            ))}
          </Table>
        ) : (
          <EmptyState title="Chưa có chính sách nào" hint="Mọi lưu lượng đi theo định tuyến nền (MPLS trước). Thêm chính sách ở SD-WAN › Chính sách chọn đường" />
        )}
      </div>
      <div className="card">
        <div className="card-head"><div><h2>Site</h2><p>Trụ sở (hub) và các chi nhánh; mỗi site một router biên nối nhiều nhà mạng.</p></div></div>
        <Table columns={['Site', 'Vai trò', 'Dải LAN', 'Router', 'Đường WAN']} empty="Chưa có site">
          {sitesIn.map((s) => (
            <tr key={s.site}>
              <td><b>{s.site}</b> <span className="muted small">{s.label}</span></td>
              <td><span className={'badge ' + (s.hub ? 'badge-primary' : '')}>{s.hub ? 'Trụ sở (hub)' : 'Chi nhánh'}</span></td>
              <td className="mono">{(s.nets ?? [s.lan]).map((n) => <div key={n}>{n}</div>)}</td>
              <td className="mono">{s.router}</td>
              <td>{s.links.map((l) => <span key={l.wan} className="nowrap" style={{ marginRight: 10 }} title={linkStatus(l, s.hub).text}><span className={'dot ' + linkStatus(l, s.hub).dot} />{l.label}</span>)}</td>
            </tr>
          ))}
        </Table>
      </div>
    </>
  )
}
