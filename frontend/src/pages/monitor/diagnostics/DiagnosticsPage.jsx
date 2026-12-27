import { useState } from 'react'
import CodeBlock from '../../../components/ui/CodeBlock'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { runIperf, runPing, runPingAll, runServiceCheck, setLink } from '../../../api/control'
import { nameWithTech } from '../../../utils/devices'
import { hostSort } from '../../../utils/lan'
import NetworkGate, { LabLink } from '../../../components/network/NetworkGate'
import { useNetworkView } from '../../../data/useNetworkView'

// Sao chép lệnh vào bộ nhớ tạm
function copyCmd(cmd) {
  navigator.clipboard?.writeText(cmd).then(
    () => toast('Đã sao chép lệnh, dán vào terminal máy ảo'),
    () => toast('Đã tạo lệnh'),
  )
}

const SERVICE_KINDS = ['dns', 'dhcp', 'web', 'mail', 'ntp', 'syslog', 'tcp']
const WEB_NAMES = ['www.congty.internal', 'www2.congty.internal', 'erp.congty.internal', 'dr-web.congty.internal', 'web.internet.test']

// Kết quả phép thử web / mail / NTP / Syslog / cổng TCP -> {summary, ok, output}
function appResult(kind, r) {
  if (kind === 'web') {
    const tls = r.tls ? `${r.tls.version}, ${r.tls.cipher}, CA ${r.tls.issuer}` : ''
    const summary = r.https_status
      ? `http://${r.name} → ${r.http_status} chuyển sang HTTPS → ${r.https_status} (${tls}, ${r.ms} ms)`
      : `http://${r.name} → ${r.http_status}${r.redirect ? ` → ${r.redirect}` : ''} (${r.ms} ms)`
    const output = [`Địa chỉ: ${r.ip}`, r.tls && `Chứng thư hết hạn: ${r.tls.not_after}`, r.body && `Trang trả về: ${r.body}`].filter(Boolean).join('\n')
    return { summary, ok: (r.https_status ?? r.http_status) === 200, output }
  }
  if (kind === 'mail') {
    const summary = `${r.delivered ? 'Thư đã tới hộp thư' : 'Thư chưa tới hộp thư'}: gửi qua SMTP 587 (STARTTLS + đăng nhập), đọc lại qua IMAPS 993 (${r.ms} ms)`
    const output = [`Máy chủ: ${r.name} (${r.ip})`, `SMTP: ${r.smtp ?? '—'}`, `Gửi khi chưa mã hóa: ${r.plain_rejected ? 'bị từ chối (đúng)' : 'được nhận (sai)'}`,
      `IMAPS: ${r.imap_error ?? `${r.imap_messages} thư trong hộp`}`].join('\n')
    return { summary, ok: !!r.delivered && !!r.plain_rejected, output }
  }
  if (kind === 'ntp') return { summary: `Máy chủ NTP ${r.server} (stratum ${r.stratum}): lệch giờ ${r.offset_ms} ms, trễ ${r.delay_ms} ms`, ok: true, output: '' }
  if (kind === 'syslog') {
    return r.delivered
      ? { summary: `Máy chủ Syslog ${r.server} đã nhận dòng thử ${r.tag}`, ok: true, output: r.stored?.msg ?? '' }
      : { summary: `Đã gửi dòng thử ${r.tag} nhưng máy chủ Syslog ${r.server} chưa nhận (tường lửa chặn?)`, ok: false, output: '' }
  }
  return { summary: `Mở được kết nối ${r.host}:${r.port} sau ${r.ms} ms${r.banner ? ` · lời chào: ${r.banner}` : ''}`, ok: true, output: '' }
}

// Kết quả phép thử dịch vụ -> {summary, ok, output}
function serviceResult(kind, r) {
  if (r.error) return { summary: r.error, ok: false, output: '' }
  if (!['dns', 'dhcp'].includes(kind)) return appResult(kind, r)
  if (kind === 'dns') {
    const ips = r.answers ?? []
    const summary = r.rcode !== 'NOERROR' ? `Máy chủ ${r.server} trả lời ${r.rcode} sau ${r.ms} ms`
      : ips.length ? `${r.name} → ${ips.join(', ')} (máy chủ ${r.server}, ${r.ms} ms)` : `Máy chủ ${r.server} trả lời nhưng không có bản ghi A (${r.ms} ms)`
    return { summary, ok: r.rcode === 'NOERROR' && ips.length > 0, output: '' }
  }
  const lines = [['Địa chỉ được mời', r.ip], ['Máy chủ DHCP', r.server], ['Relay (giaddr)', r.relay], ['Mặt nạ', r.mask],
    ['Gateway', (r.router ?? []).join(', ')], ['DNS', (r.dns ?? []).join(', ')], ['Miền', r.domain], ['Thời hạn (giây)', r.lease], ['Gói trả lời từ', r.from]]
  return {
    summary: `${r.type ?? 'Trả lời'}: mời ${r.ip} sau ${r.ms} ms${r.relay ? ` qua relay ${r.relay}` : ''}`,
    ok: r.type === 'OFFER' && !!r.ip,
    output: lines.filter(([, v]) => v != null && v !== '').map(([k, v]) => `${k}: ${v}`).join('\n'),
  }
}

// Công cụ chẩn đoán: ping, iperf, kiểm tra dịch vụ
function Diagnostics({ live, names, canControl, fromWeb, labLink }) {
  const [tool, setTool] = useState({ kind: 'ping', a: '', b: '', name: 'erp.congty.internal', web: WEB_NAMES[0], server: '', port: '443' })
  const [busy, setBusy] = useState('')
  const [result, setResult] = useState(null)

  if (!live) {
    return (
      <div className="page">
        <div className="card">
          <EmptyState title="Mạng chưa chạy" hint="Ping, iperf và bật / tắt liên kết chạy trên mạng mô phỏng đang chạy (netlab-agent đang dựng mạng hoặc dựng lỗi — xem Hệ thống › Mạng mô phỏng).">
            {labLink}
          </EmptyState>
        </div>
      </div>
    )
  }

  const hosts = live.nodes.filter((n) => n.type === 'host').map((n) => n.id).sort(hostSort)
  const links = live.links.filter((l) => l.kind !== 'control')
  const a = tool.a || hosts[0] || 'h1'
  const b = tool.b || hosts[1] || 'h2'
  const toolRunnable = fromWeb && canControl && ['ping', 'pingall', 'iperf', ...SERVICE_KINDS].includes(tool.kind)
  const dnsServer = live.nodes.find((n) => n.services?.includes('dns') && n.services.includes('dhcp')) ?? live.nodes.find((n) => n.services?.includes('dns'))
  const macOf = live.nodes.find((n) => n.id === a)?.mac ?? '<MAC>'
  const pingLines = toolRunnable ? [`${a} ping -c 1 -W 1 ${b}`, `${b} ping -c 1 -W 1 ${a}`] : [`${a} ping -c 4 ${b}`]
  const toolLines = {
    ping: pingLines, pingall: ['pingall'], iperf: [`iperf ${a} ${b}`], traceroute: [`${a} traceroute -n ${b}`], ifconfig: [`${a} ip addr`],
    dns: [`${a} dig @${dnsServer?.ip ?? '<máy chủ DNS>'} ${tool.name}`],
    dhcp: [`${a} python3 -I ibn/adapters/svc_probe.py dhcp ${a}-eth0 ${macOf}`],
    web: [`${a} python3 -I ibn/adapters/svc_probe.py web ${dnsServer?.ip ?? '<DNS>'} ${tool.web} /var/lib/netlab-agent/pki/ca.pem`],
    mail: [`${a} python3 -I ibn/adapters/svc_probe.py mail ${dnsServer?.ip ?? '<DNS>'} mail.congty.internal /var/lib/netlab-agent/pki/ca.pem <hộp thư> congty.internal`],
    ntp: [`${a} python3 -I ibn/adapters/svc_probe.py ntp ${tool.server || '<máy chủ NTP>'}`],
    syslog: [`${a} python3 -I ibn/adapters/svc_probe.py syslog <máy chủ Syslog> thu-nghiem`],
    tcp: [`${a} python3 -I ibn/adapters/svc_probe.py tcp ${tool.server || '<IP>'} ${tool.port}`],
  }[tool.kind]
  const toolCmd = toolLines.join('\n')

  const run = async (key, fn, okMsg) => {
    setBusy(key)
    try {
      const r = await fn()
      if (okMsg) toast(okMsg)
      return r
    } catch (e) {
      toast(e.message, 'error')
      return null
    } finally {
      setBusy('')
    }
  }

  const runTool = async () => {
    setResult(null)
    const fn = {
      pingall: runPingAll, ping: () => runPing(a, b), iperf: () => runIperf(a, b),
      dns: () => runServiceCheck(a, 'dns', tool.name.trim()), dhcp: () => runServiceCheck(a, 'dhcp'),
      web: () => runServiceCheck(a, 'web', tool.web.trim()), mail: () => runServiceCheck(a, 'mail'),
      ntp: () => runServiceCheck(a, 'ntp', null, { server: tool.server.trim() || null }), syslog: () => runServiceCheck(a, 'syslog'),
      tcp: () => runServiceCheck(a, 'tcp', null, { server: tool.server.trim(), port: Number(tool.port) }),
    }[tool.kind]
    const r = await run('tool', fn, null)
    if (!r) return
    if (SERVICE_KINDS.includes(tool.kind)) {
      setResult(serviceResult(tool.kind, r))
      return
    }
    const summary = tool.kind === 'iperf' ? `Băng thông: ${r.mbps} Mbit/s (đo ở máy nhận)`
      : tool.kind === 'ping' ? `Mất gói: ${r.loss}% (2 gói, mỗi chiều 1 gói)` : `Mất gói: ${r.loss}%`
    setResult({ summary, ok: tool.kind === 'iperf' || r.loss === 0, output: r.output })
  }

  const toggleLink = (l) =>
    run(`link:${l.source}-${l.target}`, () => setLink(l.source, l.target, l.up === false), l.up === false ? 'Đã bật lại liên kết' : 'Đã tắt liên kết')

  const hostSelect = (value, onChange, label) => (
    <select className="input" style={{ width: 170 }} aria-label={label} value={value} onChange={onChange}>
      {(hosts.length ? hosts : ['h1', 'h2']).map((h) => <option key={h} value={h}>{nameWithTech(names, h)}</option>)}
    </select>
  )

  return (
    <div className="page page-fill">
      <div className="grid-2">
        <div className="card">
          <div className="card-head"><div><h2>Công cụ kiểm tra</h2><p>{toolRunnable ? 'Chạy ngay trên mạng đang chạy.' : 'Lệnh gõ ở dòng mininet>.'}</p></div></div>
          <div className="card-body">
            <div className="inline-fields" style={{ marginBottom: 10 }}>
              <select className="input" style={{ width: 150 }} aria-label="Công cụ" value={tool.kind} onChange={(e) => { setTool({ ...tool, kind: e.target.value }); setResult(null) }}>
                <option value="ping">ping</option>
                <option value="pingall">pingall</option>
                <option value="iperf">iperf (băng thông)</option>
                <option value="traceroute">traceroute</option>
                <option value="ifconfig">xem địa chỉ</option>
                <option value="dns">DNS (phân giải tên)</option>
                <option value="dhcp">DHCP (xin IP thử)</option>
                <option value="web">Web HTTPS</option>
                <option value="mail">Mail (SMTP, IMAPS)</option>
                <option value="ntp">NTP (giờ)</option>
                <option value="syslog">Syslog</option>
                <option value="tcp">Cổng TCP</option>
              </select>
              {tool.kind !== 'pingall' && hostSelect(a, (e) => setTool({ ...tool, a: e.target.value }), 'Host nguồn')}
              {['ping', 'iperf', 'traceroute'].includes(tool.kind) && hostSelect(b, (e) => setTool({ ...tool, b: e.target.value }), 'Host đích')}
              {tool.kind === 'dns' && (
                <input className="input mono" style={{ width: 220 }} aria-label="Tên cần phân giải" value={tool.name}
                  onChange={(e) => setTool({ ...tool, name: e.target.value })} />
              )}
              {tool.kind === 'web' && (
                <>
                  <input className="input mono" style={{ width: 220 }} aria-label="Tên máy chủ web" list="diag-web-names" value={tool.web}
                    onChange={(e) => setTool({ ...tool, web: e.target.value })} />
                  <datalist id="diag-web-names">{WEB_NAMES.map((n) => <option key={n} value={n} />)}</datalist>
                </>
              )}
              {['ntp', 'tcp'].includes(tool.kind) && (
                <input className="input mono" style={{ width: 150 }} aria-label="IP máy đích" placeholder={tool.kind === 'ntp' ? 'mặc định: máy chủ AD' : 'IP máy đích'}
                  value={tool.server} onChange={(e) => setTool({ ...tool, server: e.target.value })} />
              )}
              {tool.kind === 'tcp' && (
                <input className="input mono" style={{ width: 90 }} aria-label="Cổng" type="number" min="1" max="65535" value={tool.port}
                  onChange={(e) => setTool({ ...tool, port: e.target.value })} />
              )}
            </div>
            {tool.kind === 'dhcp' && <p className="muted small">Gửi DHCPDISCOVER từ cổng của máy đã chọn và chỉ đọc gói OFFER: không nhận địa chỉ, không đổi IP đang dùng.</p>}
            {tool.kind === 'web' && <p className="muted small">Mở http:// rồi theo chuyển hướng sang https://, kiểm tra chứng thư theo CA nội bộ; tường lửa vùng quyết định máy nào vào được.</p>}
            {tool.kind === 'mail' && <p className="muted small">Gửi một thư qua cổng 587 (bắt buộc STARTTLS và đăng nhập) rồi đọc lại qua IMAPS 993; thử cả gửi khi chưa mã hóa (phải bị từ chối).</p>}
            {tool.kind === 'syslog' && <p className="muted small">Gửi một dòng nhật ký UDP 514 tới máy chủ Syslog rồi tìm lại dòng đó trong kho nhật ký.</p>}
            <CodeBlock lines={toolLines} />
            {toolRunnable ? (
              <button type="button" className="btn btn-sm mt" disabled={!!busy} onClick={runTool}>
                <Icon name="play" size={14} /> {busy === 'tool' ? (tool.kind === 'iperf' ? 'Đang đo (~5 giây)...' : 'Đang chạy...') : 'Chạy'}
              </button>
            ) : (
              <button type="button" className="btn btn-sm mt" disabled={!canControl} onClick={() => copyCmd(toolCmd)}>Sao chép lệnh</button>
            )}
            {result && (
              <div className="mt">
                <div className={'msg ' + (result.ok ? 'msg-success' : 'msg-warning')}>{result.summary}</div>
                {result.output && <pre className="code mt" style={{ maxHeight: 220 }}>{result.output}</pre>}
              </div>
            )}
          </div>
        </div>

        <div className="card">
          <div className="card-head"><div><h2>Bật / tắt liên kết</h2><p>Giả lập sự cố đứt cáp; sơ đồ và cảnh báo cập nhật theo.</p></div></div>
          {links.length ? (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Liên kết</th><th>Trạng thái</th><th /></tr></thead>
                <tbody>
                  {links.map((l, i) => {
                    const key = `link:${l.source}-${l.target}`
                    const cmd = `link ${l.source} ${l.target} ${l.up === false ? 'up' : 'down'}`
                    return (
                      <tr key={`${l.source}-${l.target}-${l.iface ?? i}`}>
                        <td>{nameWithTech(names, l.source)} ↔ {nameWithTech(names, l.target)}</td>
                        <td className="nowrap">{l.up === false ? <><span className="dot dot-down" />Mất</> : <><span className="dot dot-up" />Hoạt động</>}</td>
                        <td className="row-actions">
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            disabled={!canControl || !!busy}
                            title={fromWeb ? undefined : 'Sao chép lệnh để chạy ở dòng mininet>'}
                            onClick={() => (fromWeb ? toggleLink(l) : copyCmd(cmd))}
                          >
                            {busy === key ? '...' : l.up === false ? 'Bật lại' : 'Tắt'}
                          </button>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState title="Không có liên kết" />
          )}
        </div>
      </div>
    </div>
  )
}

// Trang Chẩn đoán
export default function DiagnosticsPage() {
  const v = useNetworkView()
  if (!v.ready) return <NetworkGate view={v} />
  return (
    <Diagnostics live={v.liveData} names={v.names} canControl={v.canControl} fromWeb={v.fromWeb}
      labLink={v.manage ? <LabLink netParam={v.netParam} /> : null} />
  )
}
