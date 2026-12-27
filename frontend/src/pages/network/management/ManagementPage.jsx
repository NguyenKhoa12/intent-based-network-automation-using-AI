import { useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import LabFrame, { ErrorList, StatGrid, StateBadge } from '../../../components/network/LabFrame'
import NetworkGate from '../../../components/network/NetworkGate'
import { checkSsh, getLabSummary, pollSnmp, usePoll } from '../../../api/lab'
import { useNetworkView } from '../../../data/useNetworkView'
import { nameWithTech } from '../../../utils/devices'
import { fmtBytes, fmtDuration } from '../../../utils/format'
import { hostSort } from '../../../utils/lan'

// Kết quả hỏi SNMPv3: thông tin hệ thống và bảng cổng
function SnmpResult({ r, names }) {
  if (!r.success) return <div className="msg msg-warning">{nameWithTech(names, r.src)} không hỏi được SNMP của {r.router} ({r.ip}): {r.error}</div>
  const sys = r.system ?? {}
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>SNMPv3 · {sys.name ?? r.router}</h2>
          <p>{nameWithTech(names, r.src)} hỏi {r.ip} bằng SNMPv3 authPriv (SHA + AES) trong {r.ms} ms</p>
        </div>
      </div>
      <div className="card-body">
        <dl className="kv">
          <dt>Mô tả</dt><dd className="small">{sys.descr ?? '—'}</dd>
          <dt>Vị trí</dt><dd>{sys.location ?? '—'}</dd>
          <dt>Thời gian chạy</dt><dd>{sys.uptime_s != null ? fmtDuration(sys.uptime_s * 1000) : '—'}</dd>
          <dt>Số cổng</dt><dd>{sys.ifnumber ?? '—'}</dd>
        </dl>
      </div>
      <div className="table-wrap">
        <table className="table">
          <thead><tr><th>#</th><th>Cổng</th><th>Trạng thái</th><th>Nhận</th><th>Gửi</th></tr></thead>
          <tbody>
            {(r.interfaces ?? []).map((i) => (
              <tr key={i.index}>
                <td>{i.index}</td>
                <td className="mono small">{i.descr}</td>
                <td><StateBadge ok={i.oper === 'up'}>{i.oper}</StateBadge></td>
                <td className="num">{fmtBytes(i.in)}</td>
                <td className="num">{fmtBytes(i.out)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// Quản trị thiết bị: SSH chỉ bằng khóa, SNMPv3 chỉ cho máy trong VLAN quản trị
function ManagementView({ data, names, hosts, canControl, nodeIn }) {
  const mgmt = data.mgmt ?? {}
  const routers = Object.entries(mgmt.routers ?? {}).filter(([n]) => !nodeIn || nodeIn(n))
  const [src, setSrc] = useState(mgmt.noc ?? hosts[0] ?? '')
  const [busy, setBusy] = useState('')
  const [snmp, setSnmp] = useState(null)
  const [ssh, setSsh] = useState(null)

  const run = async (key, fn, set) => {
    setBusy(key)
    try {
      set(await fn())
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy('')
    }
  }

  return (
    <>
      <ErrorList errors={mgmt.errors} />
      <StatGrid stats={[
        ['Router mở SSH', routers.filter(([, r]) => r.ssh).length, 'chỉ đăng nhập bằng khóa, có biển cảnh báo'],
        ['Router trả lời SNMPv3', routers.filter(([, r]) => r.snmp).length, 'authPriv: SHA + AES, chỉ đọc'],
        ['Máy quản trị (NOC)', mgmt.noc ? nameWithTech(names, mgmt.noc) : '—', 'VLAN 99, được CoPP cho vào'],
      ]} />
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Quản trị thiết bị</h2>
            <p>CoPP trên router chỉ nhận SSH (cổng 22) và SNMP (cổng 161) từ VLAN quản trị; máy khác bị chặn ngay ở router. Chọn máy nguồn rồi thử.</p>
          </div>
          <select className="input" style={{ width: 230 }} aria-label="Máy nguồn" value={src} onChange={(e) => setSrc(e.target.value)}>
            {hosts.map((h) => <option key={h} value={h}>{nameWithTech(names, h)}{h === mgmt.noc ? ' · NOC' : ''}</option>)}
          </select>
        </div>
        {routers.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Router</th><th>Chi nhánh</th><th>IP quản trị</th><th>SSH</th><th>SNMPv3</th><th /></tr></thead>
              <tbody>
                {routers.map(([name, r]) => (
                  <tr key={name}>
                    <td>{nameWithTech(names, name)}</td>
                    <td>{r.site}</td>
                    <td className="mono small">{r.ip}</td>
                    <td><StateBadge ok={r.ssh}>{r.ssh ? 'Đang mở' : 'Chưa chạy'}</StateBadge></td>
                    <td><StateBadge ok={r.snmp}>{r.snmp ? 'Đang mở' : 'Chưa chạy'}</StateBadge></td>
                    <td className="row-actions nowrap">
                      <button type="button" className="btn btn-ghost btn-sm" disabled={!canControl || !!busy || !r.snmp || !src}
                        onClick={() => run(`snmp:${name}`, () => pollSnmp(name, src), setSnmp)}>
                        {busy === `snmp:${name}` ? 'Đang hỏi...' : 'Hỏi SNMP'}
                      </button>
                      <button type="button" className="btn btn-ghost btn-sm" disabled={!canControl || !!busy || !r.ssh || !src}
                        onClick={() => run(`ssh:${name}`, () => checkSsh(name, src), setSsh)}>
                        {busy === `ssh:${name}` ? 'Đang thử...' : 'Thử SSH'}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState title="Chưa có router nào mở quản trị" hint="Xem lỗi ở trên (máy ảo cần gói openssh-server, snmpd, snmp)." />
        )}
      </div>
      {ssh && (
        <div className={'msg ' + (ssh.success ? 'msg-success' : 'msg-warning')}>
          <Icon name={ssh.success ? 'check' : 'alertTriangle'} size={14} /> SSH từ {nameWithTech(names, ssh.src)} vào {ssh.router} ({ssh.ip}):{' '}
          {ssh.success ? `vào được sau ${ssh.ms} ms` : `không vào được (${ssh.ms} ms) — CoPP chặn máy ngoài VLAN quản trị`}
          {ssh.output && <pre className="code mt" style={{ maxHeight: 180 }}>{ssh.output}</pre>}
        </div>
      )}
      {snmp && <SnmpResult r={snmp} names={names} />}
    </>
  )
}

// Trang Hạ tầng › Quản trị thiết bị
export default function ManagementPage() {
  const v = useNetworkView()
  const [state, reload] = usePoll(getLabSummary, v.ready && !!v.liveData, 0)
  if (!v.ready) return <NetworkGate view={v} />
  const hosts = (v.liveData?.nodes ?? []).filter((n) => n.type === 'host').map((n) => n.id).sort(hostSort)
  return (
    <LabFrame v={v} state={state} reload={reload} what="Quản trị thiết bị">
      {state.data && <ManagementView data={state.data} names={v.names} hosts={hosts} canControl={v.canControl} nodeIn={v.nodeIn} />}
    </LabFrame>
  )
}
