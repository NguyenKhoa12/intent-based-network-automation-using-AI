import { Link } from 'react-router-dom'
import EmptyState from '../../../components/ui/EmptyState'
import LabFrame, { ErrorList, StatGrid, StateBadge } from '../../../components/network/LabFrame'
import NetworkGate from '../../../components/network/NetworkGate'
import { getLabSummary, usePoll } from '../../../api/lab'
import { useNetworkView } from '../../../data/useNetworkView'
import { nameWithTech } from '../../../utils/devices'

// Máy chủ ứng dụng thật chạy trên các host: web HTTPS, mail, NTP, Syslog, AD, tệp, ERP, tổng đài, camera, máy in
function ServicesView({ data, names, nodeIn }) {
  const apps = data.apps ?? {}
  const servers = (data.servers ?? []).filter((s) => !nodeIn || nodeIn(s.node) || s.ip.startsWith('203.'))
  const running = servers.filter((s) => s.running).length
  const logs = data.logs ?? {}
  return (
    <>
      <ErrorList errors={[...(apps.errors ?? []), ...(logs.errors ?? [])]} />
      <StatGrid stats={[
        ['Máy chủ đang chạy', `${running}/${servers.length}`],
        ['Dùng TLS (CA nội bộ)', servers.filter((s) => s.tls).length, 'HTTPS, SMTP STARTTLS, IMAPS'],
        ['Máy chủ Syslog', apps.syslog ? `${nameWithTech(names, apps.syslog.node)}` : '—', apps.syslog?.ip],
        ['Router gửi nhật ký', (logs.routers ?? []).length, 'tường lửa, BIRD, VRRP, đồng bộ phiên'],
      ]} />
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Máy chủ & dịch vụ</h2>
            <p>
              Mỗi máy chủ chạy dịch vụ thật trên đúng cổng của nó: tường lửa vùng, ACL, chính sách SD-WAN tác động lên lưu lượng thật.
              Tên miền phân giải qua DNS nội bộ (congty.internal); web công khai trên Internet mô phỏng là web.internet.test.
              Thử từ một máy ở <Link to="/monitor/diagnostics">Giám sát › Kiểm tra kết nối</Link>.
            </p>
          </div>
        </div>
        {servers.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Máy chủ</th><th>Tên miền</th><th>IP</th><th>Dịch vụ</th><th>Cổng</th><th>TLS</th><th>Trạng thái</th></tr></thead>
              <tbody>
                {servers.map((s) => (
                  <tr key={s.node}>
                    <td>{nameWithTech(names, s.node)}</td>
                    <td className="mono small">{s.name}</td>
                    <td className="mono small">{s.ip}</td>
                    <td className="small">{(s.labels ?? s.apps).join(' · ')}</td>
                    <td className="mono small">{s.ports.join(' ')}</td>
                    <td>{s.tls ? <span className="badge badge-primary">CA nội bộ</span> : '—'}</td>
                    <td><StateBadge ok={s.running}>{s.running ? 'Đang chạy' : 'Không chạy'}</StateBadge></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState title="Chưa có máy chủ ứng dụng" />
        )}
      </div>
    </>
  )
}

// Trang Hạ tầng › Máy chủ & dịch vụ
export default function ServicesPage() {
  const v = useNetworkView()
  const [state, reload] = usePoll(getLabSummary, v.ready && !!v.liveData, 15000)
  if (!v.ready) return <NetworkGate view={v} />
  return (
    <LabFrame v={v} state={state} reload={reload} what="Máy chủ & dịch vụ">
      {state.data && <ServicesView data={state.data} names={v.names} nodeIn={v.nodeIn} />}
    </LabFrame>
  )
}
