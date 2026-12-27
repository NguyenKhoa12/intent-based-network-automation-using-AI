import { useCallback, useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import LabFrame from '../../../components/network/LabFrame'
import NetworkGate from '../../../components/network/NetworkGate'
import { getSyslog, usePoll } from '../../../api/lab'
import { useNetworkView } from '../../../data/useNetworkView'
import { nameWithTech } from '../../../utils/devices'
import { downloadCsv, fmtTime } from '../../../utils/format'

const SEV = ['Khẩn cấp', 'Báo động', 'Nghiêm trọng', 'Lỗi', 'Cảnh báo', 'Chú ý', 'Thông tin', 'Gỡ lỗi']
// Màu nhãn theo mức nghiêm trọng syslog: lỗi trở lên đỏ, cảnh báo vàng, chú ý xanh
const SEV_CLASS = (s) => (s <= 3 ? 'badge-danger' : s === 4 ? 'badge-warning' : s === 5 ? 'badge-primary' : '')
const HEADER = /^[A-Z][a-z]{2} [ \d]\d \d\d:\d\d:\d\d \S+ /

// Bảng nhật ký tập trung với bộ lọc chữ, máy gửi, mức nghiêm trọng
function SyslogView({ data, names, nodeIn, filters, setFilters, auto, setAuto, reload }) {
  const rows = data.rows.filter((r) => !nodeIn || !r.host || nodeIn(r.host))
  const hosts = [...new Set(data.rows.map((r) => r.host).filter(Boolean))].sort()
  const set = (k) => (e) => setFilters({ ...filters, [k]: e.target.value })
  const exportCsv = () =>
    downloadCsv('nhat-ky-syslog.csv', ['Thời gian', 'Máy gửi', 'IP nguồn', 'Mức', 'Nội dung'],
      rows.map((r) => [fmtTime(r.t * 1000), r.host ?? '', r.src, SEV[r.sev] ?? r.sev, r.msg]))
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Nhật ký tập trung</h2>
          <p>
            {data.collector
              ? <>Máy chủ Syslog {nameWithTech(names, data.collector.node)} ({data.collector.ip}, UDP 514) nhận nhật ký của mọi router: gói bị tường lửa chặn, phiên BFD / BGP / OSPF, đổi vai VRRP, đồng bộ phiên.</>
              : 'Mạng đang chạy không có máy chủ Syslog (host bí danh syslog).'}
          </p>
        </div>
        <div className="inline-fields">
          <button type="button" className="btn btn-ghost btn-sm" onClick={reload}><Icon name="refresh" size={14} /> Đọc lại</button>
          <button type="button" className="btn btn-ghost btn-sm" disabled={!rows.length} onClick={exportCsv}><Icon name="download" size={14} /> Xuất CSV</button>
        </div>
      </div>
      <div className="card-body">
        <div className="inline-fields">
          <input className="input" style={{ width: 240 }} placeholder="Tìm trong nội dung (vd. deny, BFD, policy=12)" aria-label="Tìm trong nội dung"
            value={filters.query} onChange={set('query')} />
          <select className="input" style={{ width: 170 }} aria-label="Máy gửi" value={filters.src} onChange={set('src')}>
            <option value="">Mọi máy gửi</option>
            {hosts.map((h) => <option key={h} value={h}>{h}</option>)}
          </select>
          <select className="input" style={{ width: 190 }} aria-label="Mức nghiêm trọng" value={filters.minSev} onChange={set('minSev')}>
            <option value="">Mọi mức</option>
            {SEV.map((s, i) => <option key={s} value={i}>Từ {s.toLowerCase()} trở lên ({i})</option>)}
          </select>
          <label className="small nowrap"><input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} /> Tự cập nhật 5 giây</label>
        </div>
      </div>
      {rows.length ? (
        <div className="table-wrap" style={{ maxHeight: 560, overflowY: 'auto' }}>
          <table className="table">
            <thead><tr><th>Thời gian</th><th>Máy gửi</th><th>Mức</th><th>Nội dung</th></tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={`${r.t}-${i}`}>
                  <td className="small nowrap">{fmtTime(r.t * 1000)}</td>
                  <td className="small nowrap">{r.host ? nameWithTech(names, r.host) : r.src}</td>
                  <td><span className={'badge ' + SEV_CLASS(r.sev)}>{SEV[r.sev] ?? r.sev}</span></td>
                  <td className="mono small">{r.msg.replace(HEADER, '')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState title="Chưa có dòng nhật ký nào khớp" hint="Thử ping qua tường lửa một luồng bị chặn, hoặc tắt một đường WAN để router ghi phiên BFD / BGP down." />
      )}
    </div>
  )
}

// Trang Giám sát › Nhật ký tập trung
export default function SyslogPage() {
  const v = useNetworkView()
  const [filters, setFilters] = useState({ query: '', src: '', minSev: '' })
  const [auto, setAuto] = useState(true)
  const fetcher = useCallback(() => getSyslog({ query: filters.query.trim(), src: filters.src, minSev: filters.minSev, limit: 300 }), [filters])
  const [state, reload] = usePoll(fetcher, v.ready && !!v.liveData, auto ? 5000 : 0)
  if (!v.ready) return <NetworkGate view={v} />
  return (
    <LabFrame v={v} state={state} reload={reload} what="Nhật ký tập trung">
      {state.data && (
        <SyslogView data={state.data} names={v.names} nodeIn={v.nodeIn} filters={filters} setFilters={setFilters} auto={auto} setAuto={setAuto} reload={reload} />
      )}
    </LabFrame>
  )
}
