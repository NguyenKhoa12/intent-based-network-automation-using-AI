import { useCallback, useEffect, useState } from 'react'
import TablePage from '../../components/ui/TablePage'
import Icon from '../../components/ui/Icon'
import { toast } from '../../components/ui/toast'
import { getEndpoints, getIpam } from '../../api/nms'
import { fmtAgo, fmtTime } from '../../utils/format'

const KIND_BADGE = { lan: 'badge-primary', intent: 'badge-success', wan: 'badge-warning', loopback: '', p2p: '', public: 'badge-danger', other: '' }
const EP_STATUS = { ok: ['badge-success', 'Đúng vị trí'], moved: ['badge-warning', 'Sai cổng'], unknown: ['badge-danger', 'Thiết bị lạ'] }
// Màu thanh mức dùng dải IP
const meterClass = (u) => (u == null ? '' : u >= 90 ? ' status-bad' : u >= 70 ? ' status-warn' : ' status-good')

// Các địa chỉ trong một dải IP
function SubnetDetail({ s }) {
  return (
    <div className="small" style={{ maxHeight: 260, overflow: 'auto' }}>
      <table className="table">
        <thead><tr><th>IP</th><th>Thiết bị</th><th>Cổng</th><th>MAC</th></tr></thead>
        <tbody>
          {s.addresses.map((a) => (
            <tr key={a.ip + a.node + (a.iface ?? '')}>
              <td className="mono">{a.ip}{s.conflicts.includes(a.ip) && <span className="badge badge-danger" style={{ marginLeft: 6 }}>Trùng</span>}</td>
              <td>{a.node}</td><td className="mono">{a.iface ?? '—'}</td><td className="mono">{a.mac ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// Bảng dải IP hoặc thiết bị đầu cuối (IPAM)
export default function IpamView({ view = 'subnets', networkKey, isRunning, nodeIn }) {
  const [ipam, setIpam] = useState(null)
  const [eps, setEps] = useState(null)
  const [error, setError] = useState('')
  const [open, setOpen] = useState({})
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')

  const load = useCallback((fresh = false) => {
    getIpam(networkKey, fresh).then((d) => { setIpam(d); setError('') }, (e) => setError(e.message))
    if (isRunning) getEndpoints(networkKey, fresh).then(setEps, (e) => setEps({ error: e.message, items: [] }))
    else getEndpoints(networkKey).then(setEps, () => setEps(null))
  }, [networkKey, isRunning])
  useEffect(() => {
    load()
    const t = setInterval(() => load(), 30000)
    return () => clearInterval(t)
  }, [load])

  const sm = ipam?.summary
  const epSum = eps?.summary
  const scopedEps = (eps?.items ?? []).filter((e) => !nodeIn || nodeIn(e.node || e.switch))
  const epCount = (s) => scopedEps.filter((e) => e.status === s).length
  const scopedSubnets = (ipam?.subnets ?? []).filter((s) => !nodeIn || s.addresses.some((a) => nodeIn(a.node)))
  const scopedConflicts = (ipam?.conflicts ?? []).filter((c) => !nodeIn || c.nodes.some(nodeIn))
  const usedIn = (s) => (nodeIn ? new Set(s.addresses.filter((a) => nodeIn(a.node)).map((a) => a.ip)).size : s.used)
  const source = ipam ? (ipam.source === 'live' ? 'Đọc thật trong thiết bị' : ipam.source === 'file' ? 'Theo file topo (mạng chưa chạy)' : 'Theo trạng thái mạng') : ''
  const stats = view === 'endpoints'
    ? [
      ['Thiết bị đầu cuối', epSum ? scopedEps.length : '—', eps?.running ? 'MAC switch đang học được' : 'Cần mạng đang chạy'],
      ['Đúng vị trí', epSum ? epCount('ok') : '—', 'MAC ở đúng cổng của thiết bị'],
      ['Thiết bị lạ', epSum ? epCount('unknown') : '—', 'MAC không thuộc thiết bị nào'],
      ['Sai cổng', epSum ? epCount('moved') : '—', 'MAC xuất hiện ở cổng của máy khác'],
    ]
    : [
      ['Dải IP', sm ? scopedSubnets.length : '—', source],
      ['Địa chỉ đang dùng', sm ? scopedSubnets.reduce((n, s) => n + usedIn(s), 0) : '—', sm ? `Trên ${scopedSubnets.length} dải` : ''],
      ['Xung đột IP', sm ? scopedConflicts.length : '—', 'Cùng IP trên hai thiết bị'],
      ['Dải gần đầy', sm ? scopedSubnets.filter((s) => s.utilization != null && s.utilization >= 90).length : '—', 'Dùng trên 90% địa chỉ'],
    ]
  const head = (
    <>
      <div className="stat-grid">
        {stats.map(([label, value, hint]) => (
          <div className="card stat-card" key={label}>
            <div><div className="stat-label">{label}</div><div className="stat-value">{value}</div>{hint && <div className="muted small">{hint}</div>}</div>
          </div>
        ))}
      </div>
      {scopedConflicts.length > 0 && (
        <div className="msg msg-error" style={{ marginBottom: 12 }}>
          Xung đột IP: {scopedConflicts.map((c) => `${c.ip} trên ${c.nodes.join(' và ')}`).join('; ')} — hai máy cùng IP thì lưu lượng tới IP đó lúc tới máy này, lúc tới máy kia.
        </div>
      )}
      {ipam?.note && <div className="msg msg-warning" style={{ marginBottom: 12 }}>{ipam.note}</div>}
    </>
  )
  const refresh = <button type="button" className="btn btn-ghost" onClick={() => { load(true); toast('Đang đọc lại địa chỉ trong thiết bị...') }}><Icon name="refresh" size={16} /> Đọc lại</button>

  if (view === 'endpoints') {
    const items = scopedEps.filter((e) => !status || e.status === status)
    return (
      <TablePage
        top={head}
        columns={['MAC', 'IP', 'Thiết bị', 'Switch · cổng', 'VLAN', 'Trạng thái', 'Lần đầu thấy', 'Lần cuối thấy']}
        rows={items.map((e) => [
          <span key="m" className="mono small">{e.mac}</span>,
          <span key="i" className="mono">{e.ip ?? '—'}</span>,
          e.node ? <span key="n">{e.node}{e.iface && <div className="muted small mono">{e.iface}</div>}</span> : <span key="n" className="muted">không rõ</span>,
          <span key="p" className="mono small">{e.switch} · {e.port}{e.peer && e.status !== 'ok' && <div className="muted">cổng nối {e.peer}</div>}</span>,
          e.vlan || '—',
          <span key="s" className={'badge ' + (EP_STATUS[e.status]?.[0] ?? '')}>{EP_STATUS[e.status]?.[1] ?? e.status}</span>,
          <span key="f" className="small nowrap">{e.first_seen ? fmtTime(e.first_seen * 1000) : '—'}</span>,
          <span key="l" className="small nowrap" title={e.last_seen ? fmtTime(e.last_seen * 1000) : ''}>{e.last_seen ? fmtAgo(e.last_seen * 1000) : '—'}</span>,
        ])}
        filters={
          <select className="input" aria-label="Lọc trạng thái" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Mọi trạng thái</option>
            {Object.entries(EP_STATUS).map(([k, [, l]]) => <option key={k} value={k}>{l}</option>)}
          </select>
        }
        extraActions={refresh}
        emptyTitle={eps?.error || (eps ? (eps.running ? 'Switch chưa học MAC nào' : 'Mạng này chưa chạy') : 'Đang tải...')}
        emptyHint={eps?.fdb_empty ? 'Bảng MAC trống: chế độ OVS + controller mặc định của Mininet không dùng bảng MAC của switch (chế độ switch tự học và OVS + ONOS thì có). Ping vài máy để switch học MAC.' : eps && !eps.running ? 'Thiết bị đầu cuối đọc từ bảng MAC của switch khi mạng đang chạy; danh sách dưới đây (nếu có) là lần thấy gần nhất.' : undefined}
        note={<p>Tìm nhanh một máy theo IP / MAC / tên ở ô tìm kiếm: biết ngay nó cắm vào switch nào, cổng nào, VLAN nào. "Thiết bị lạ" = MAC không thuộc thiết bị nào của mạng (ví dụ máy lạ cắm vào cổng trống); "Sai cổng" = MAC của một máy lại xuất hiện ở cổng nối máy khác (giả mạo MAC / cắm nhầm). Backend quét mỗi phút và mở cảnh báo; không tự chặn — muốn chặn dùng intent chặn / ACL.</p>}
      />
    )
  }

  const subnets = scopedSubnets.filter((s) => !kind || s.kind === kind)
  return (
    <TablePage
      top={head}
      columns={['Dải', 'Loại', 'Đã dùng', 'Còn trống', 'IP trống kế tiếp', '']}
      rows={subnets.map((s) => [
        <span key="c" className="mono"><b>{s.cidr}</b>{s.conflicts.length > 0 && <span className="badge badge-danger" style={{ marginLeft: 6 }}>Xung đột</span>}</span>,
        <span key="k">
          <span className={'badge ' + KIND_BADGE[s.kind]}>{s.kind_label}</span>
          <div className="muted small">{[s.name && `LAN ${s.name}`, s.vlan && `VLAN ${s.vlan}`, s.site].filter(Boolean).join(' · ')}</div>
        </span>,
        <div key="u" style={{ minWidth: 140 }}>
          <span className="small">{s.used}/{s.size}{s.utilization != null && ` (${s.utilization}%)`}</span>
          {s.utilization != null && <div className={'meter' + meterClass(s.utilization)}><div className="meter-fill" style={{ width: `${Math.min(100, s.utilization)}%` }} /></div>}
        </div>,
        <span key="f">{s.free}{s.reserved ? <div className="muted small">{s.reserved} IP đầu để dành (gateway)</div> : null}</span>,
        <span key="n" className="mono small">{s.next_free.slice(0, 3).join(', ') || '—'}</span>,
        <div key="a">
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setOpen((o) => ({ ...o, [s.cidr]: !o[s.cidr] }))}>{open[s.cidr] ? 'Ẩn' : `Xem ${s.addresses.length} IP`}</button>
          {open[s.cidr] && <SubnetDetail s={s} />}
        </div>,
      ])}
      filters={
        <select className="input" aria-label="Lọc loại dải" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">Mọi loại dải</option>
          {[...new Set((ipam?.subnets ?? []).map((s) => s.kind))].map((k) => <option key={k} value={k}>{(ipam.subnets.find((s) => s.kind === k) || {}).kind_label}</option>)}
        </select>
      }
      extraActions={refresh}
      emptyTitle={error || (ipam ? 'Không có dải IP nào' : 'Đang tải...')}
      note={<p>Dải của LAN theo intent hiện cả khi chưa có máy; 10 địa chỉ đầu mỗi LAN để dành cho gateway (định tuyến giữa VLAN). Cấp dải IP mới: dùng intent LAN — hệ thống tự kiểm tra trùng dải.</p>}
    />
  )
}
