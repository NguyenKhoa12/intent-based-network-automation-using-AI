import { useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import { toast } from '../../../components/ui/toast'
import LabFrame, { ErrorList, StatGrid, StateBadge } from '../../../components/network/LabFrame'
import NetworkGate from '../../../components/network/NetworkGate'
import { dot1xAction, getDot1x, getL2sec, reopenL2Port, testL2sec, usePoll } from '../../../api/lab'
import { useNetworkView } from '../../../data/useNetworkView'
import { nameWithTech } from '../../../utils/devices'
import { fmtTime } from '../../../utils/format'

const TESTS = [
  ['arp', 'ARP giả', 'DAI'], ['ip', 'IP nguồn giả', 'IP Source Guard'], ['dhcp', 'DHCP giả', 'DHCP Snooping'],
  ['bpdu', 'BPDU giả', 'BPDU Guard: máy gửi BPDU như một switch lạ, cổng sẽ bị khóa'],
  ['storm', 'Bão broadcast', 'Storm Control: máy phát dồn dập khung broadcast'],
  ['guest', 'Gọi máy khách', 'Cách ly VLAN khách: ping một máy khách khác'],
]
const GUARD_EVENT = { bpdu: 'BPDU Guard khóa cổng', reopen: 'Mở lại cổng', storm: 'Bắt đầu bão broadcast', storm_end: 'Hết bão broadcast' }
const ROLE = { trusted: 'Có chứng thư (CA nội bộ)', rogue: 'Máy lạ (chứng thư tự ký)' }

// Phép thử nào hợp với cổng: bão cần meter Storm Control, gọi máy khách chỉ cho máy VLAN khách
function testFits(kind, b, guestVlan) {
  if (kind === 'storm') return !!b.storm
  if (kind === 'guest') return b.vlan === guestVlan
  return true
}

// Câu kết quả của một phép thử an ninh lớp 2
function resultText(r, names) {
  const who = nameWithTech(names, r.host)
  if (r.kind === 'bpdu') {
    if (!r.blocked) return `${who} gửi ${r.sent} BPDU nhưng cổng chưa bị khóa sau ${r.waited_s} giây (BPDU ${r.before} → ${r.after})`
    const left = r.until ? Math.max(1, Math.round((r.until * 1000 - Date.now()) / 60000)) : null
    return `${who} gửi ${r.sent} BPDU như một switch lạ: BPDU Guard đã khóa cổng ${r.iface} của ${r.switch} sau ${r.waited_s} giây${left ? `, cổng tự mở lại sau khoảng ${left} phút` : ''} (mở lại ngay ở bảng Chống vòng lặp)`
  }
  if (r.kind === 'storm') {
    return r.blocked
      ? `${who} phát ${r.sent} khung broadcast: meter cổng ${r.port} của ${r.switch} đã hủy ${r.after - r.before} gói vượt ${r.pps} gói/giây`
      : `${who} phát ${r.sent} khung broadcast nhưng chưa thấy meter hủy gói sau ${r.waited_s} giây`
  }
  if (r.kind === 'guest') {
    const cut = r.after > r.before ? `, luật cách ly chặn ${r.after - r.before} gói` : ''
    return `${who} ping ${nameWithTech(names, r.target)} (${r.target_ip}): mất ${r.loss ?? '?'}% gói${cut}${r.blocked ? ' — hai máy khách không thấy nhau' : ''}`
  }
  const what = TESTS.find((t) => t[0] === r.kind)?.[1]
  return `${who} gửi ${r.sent} gói ${what}: ` + (r.blocked ? `switch ${r.switch} cổng ${r.port} đã chặn (bộ đếm ${r.before} → ${r.after})` : `chưa thấy bộ đếm tăng sau ${r.waited_s} giây (${r.before} → ${r.after})`)
}

// Chống vòng lặp và bão broadcast: cổng BPDU Guard đã khóa (mở lại), cổng đang có bão, nhật ký gần nhất
function GuardCard({ guard, names, nodeIn, canControl, reload }) {
  const [busy, setBusy] = useState('')
  const mine = (x) => !nodeIn || nodeIn(x.host)
  const disabled = guard.bpdu.disabled.filter(mine)
  const storms = guard.storm.active.filter(mine)
  const events = guard.events.filter(mine)
  const mins = Math.round((guard.bpdu.recover_s ?? 0) / 60)
  const reopen = async (d) => {
    setBusy(d.iface)
    try {
      await reopenL2Port(d.iface, d.host)
      toast(`Đã mở lại cổng ${d.iface}`)
      reload()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy('')
    }
  }
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Chống vòng lặp và bão broadcast</h2>
          <p>
            BPDU Guard: cổng máy trạm trên switch chạy RSTP (trụ sở, CN3) mà nhận BPDU, tức có switch lạ cắm vào, bị khóa ngay{mins ? `, tự mở lại sau ${mins} phút` : ''}.
            {guard.storm.enabled ? ` Storm Control: mỗi cổng người dùng gửi tối đa ${guard.storm.pps} gói broadcast mỗi giây (tính cả ARP, DHCP), phần vượt bị meter của switch hủy.` : ''}
            {guard.isolation.enabled ? ` VLAN khách ${guard.isolation.vlan}: máy khách không gửi được tới máy khách khác, vẫn ra Internet.` : ''}
          </p>
        </div>
      </div>
      <ErrorList errors={guard.error ? [guard.error] : []} />
      <div className="card-body">
        <div className="row-actions" style={{ flexWrap: 'wrap', gap: 8 }}>
          <StateBadge ok={guard.bpdu.enabled} warn={!guard.bpdu.enabled}>BPDU Guard {guard.bpdu.enabled ? `bật · ${guard.bpdu.ports} cổng` : 'tắt'}</StateBadge>
          <StateBadge ok={guard.storm.enabled} warn={!guard.storm.enabled}>Storm Control {guard.storm.enabled ? `bật · ${guard.storm.ports} cổng` : 'tắt'}</StateBadge>
          <StateBadge ok={guard.isolation.enabled} warn={!guard.isolation.enabled}>Cách ly VLAN khách {guard.isolation.enabled ? `bật · ${guard.isolation.ports} cổng` : 'tắt'}</StateBadge>
        </div>
      </div>
      {disabled.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Cổng bị khóa</th><th>Nối máy</th><th>BPDU nhận</th><th>Khóa lúc</th><th>Tự mở lúc</th><th /></tr></thead>
            <tbody>
              {disabled.map((d) => (
                <tr key={d.iface}>
                  <td className="small">{d.switch} · {d.iface}</td>
                  <td>{nameWithTech(names, d.host)}</td>
                  <td className="mono small">{d.bpdus}</td>
                  <td className="small nowrap">{fmtTime(d.since * 1000)}</td>
                  <td className="small nowrap">{d.until ? fmtTime(d.until * 1000) : 'mở bằng tay'}</td>
                  <td className="row-actions nowrap">
                    <button type="button" className="btn btn-ghost btn-sm" disabled={!canControl || !!busy} onClick={() => reopen(d)}>
                      {busy === d.iface ? '...' : 'Mở lại cổng'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="card-body"><p className="small muted">Không có cổng nào đang bị BPDU Guard khóa.</p></div>
      )}
      {storms.length > 0 && (
        <div className="card-body">
          <h3 className="small">Cổng đang có bão broadcast</h3>
          <ul className="small">
            {storms.map((x) => (
              <li key={x.iface}>{x.switch} · {x.iface} ({nameWithTech(names, x.host)}): meter đã hủy {x.dropped} gói từ {fmtTime(x.since * 1000)}</li>
            ))}
          </ul>
        </div>
      )}
      {events.length > 0 && (
        <div className="card-body">
          <h3 className="small">Sự kiện gần nhất</h3>
          <ul className="small">
            {events.slice(0, 10).map((e) => (
              <li key={`${e.time}-${e.iface}-${e.event}`}>{fmtTime(e.time * 1000)} · {GUARD_EVENT[e.event] ?? e.event} · {e.switch} · {e.iface} ({nameWithTech(names, e.host)}): {e.text}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

// Bảng gắn kết DHCP Snooping / DAI / IP Source Guard và các phép thử gửi gói giả mạo
function L2Card({ data, names, nodeIn, canControl, reload }) {
  const rows = data.bindings.filter((b) => !nodeIn || nodeIn(b.host))
  const [busy, setBusy] = useState('')
  const [result, setResult] = useState(null)
  const test = async (host, kind) => {
    setBusy(`${host}:${kind}`)
    setResult(null)
    try {
      setResult(await testL2sec(host, kind))
      reload()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy('')
    }
  }
  const total = (k) => rows.reduce((a, b) => a + (b.blocked?.[k] ?? 0), 0)
  const stormDropped = rows.reduce((a, b) => a + (b.storm?.dropped ?? 0), 0)
  const guestVlan = data.guard?.isolation?.vlan ?? 110
  return (
    <>
      <ErrorList errors={data.info?.errors} />
      <StatGrid stats={[
        ['Cổng được bảo vệ', rows.length, 'cổng máy người dùng ở trụ sở và CN3'],
        ['ARP giả bị chặn (DAI)', total('arp')],
        ['Gói IP nguồn giả bị chặn', total('ip'), 'IP Source Guard'],
        ['Gói DHCP giả bị chặn', total('dhcp'), 'DHCP Snooping'],
        ...(data.guard ? [['Gói bão broadcast bị hủy', stormDropped, 'Storm Control'], ['Cổng BPDU Guard đang khóa', data.guard.bpdu.disabled.filter((d) => !nodeIn || nodeIn(d.host)).length]] : []),
      ]} />
      <div className="card">
        <div className="card-head">
          <div>
            <h2>An ninh lớp 2</h2>
            <p>Switch chỉ cho mỗi cổng gửi ARP và gói IP đúng cặp IP / MAC trong bảng gắn kết, chặn máy chủ DHCP giả trên cổng người dùng. Bấm thử để máy đó gửi gói giả mạo thật và xem bộ đếm gói bị chặn tăng.</p>
          </div>
        </div>
        {result && (
          <div className={'msg ' + (result.blocked ? 'msg-success' : 'msg-warning')} style={{ margin: '0 16px 12px' }}>
            {resultText(result, names)}
          </div>
        )}
        {rows.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>Máy</th><th>IP</th><th>MAC</th><th>Switch / cổng</th><th>VLAN</th><th>Bị chặn: ARP · IP · DHCP</th><th>Bão hủy · khách chặn</th><th>Thử gửi gói giả</th></tr>
              </thead>
              <tbody>
                {rows.map((b) => (
                  <tr key={b.host}>
                    <td>{nameWithTech(names, b.host)}</td>
                    <td className="mono small">{b.ip}</td>
                    <td className="mono small">{b.mac}</td>
                    <td className="small">{b.switch} · {b.iface}{b.sdn && <span className="badge badge-primary" style={{ marginLeft: 6 }} title="ONOS 2.7 không so được IP trong gói ARP qua REST: DAI ở cổng này chỉ kiểm MAC nguồn">ONOS · DAI theo MAC</span>}</td>
                    <td>{b.vlan ?? '—'}</td>
                    <td className="mono small">{b.blocked.arp} · {b.blocked.ip} · {b.blocked.dhcp}</td>
                    <td className="mono small">{b.storm ? b.storm.dropped : '—'} · {b.vlan === guestVlan ? (b.blocked.guest ?? 0) : '—'}</td>
                    <td>
                      <div className="row-actions wrap">
                        {TESTS.filter(([k]) => testFits(k, b, guestVlan)).map(([k, label, rule]) => (
                          <button key={k} type="button" className="btn btn-ghost btn-sm" title={rule} disabled={!canControl || !!busy} onClick={() => test(b.host, k)}>
                            {busy === `${b.host}:${k}` ? '...' : label}
                          </button>
                        ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState title="Chưa có cổng nào được bảo vệ" />
        )}
        <div className="card-body">
          <p className="small muted">Luật trên switch (độ ưu tiên): {data.rules.map((r) => `${r.name} (${r.priority})`).join(' · ')}</p>
        </div>
      </div>
    </>
  )
}

// Cổng 802.1X: trạng thái xác thực, đăng xuất / đăng nhập lại
function Dot1xCard({ data, names, nodeIn, canControl, reload }) {
  const ports = data.ports.filter((p) => !nodeIn || nodeIn(p.host))
  const events = data.events.filter((e) => !nodeIn || nodeIn(e.host))
  const [busy, setBusy] = useState('')
  const act = async (host, action) => {
    setBusy(`${host}:${action}`)
    try {
      const r = await dot1xAction(host, action)
      if (r.success) toast(`${host}: cổng ${r.blocked ? 'đang chặn' : 'đã mở'}`)
      else toast(`${host} không nhận lệnh 802.1X (cổng ${r.blocked ? 'đang chặn' : 'đang mở'})${r.output ? `: ${r.output}` : ''}`, 'error')
      reload()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy('')
    }
  }
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Xác thực cổng 802.1X</h2>
          <p>Cổng switch nối máy khai báo 802.1X bị chặn đến khi máy xác thực EAP-TLS thành công với máy chủ xác thực (chứng thư do CA nội bộ cấp); máy lạ dùng chứng thư tự ký nên cổng giữ nguyên trạng thái chặn.</p>
        </div>
      </div>
      <ErrorList errors={data.info?.errors} />
      {ports.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Máy</th><th>Loại máy</th><th>Switch / cổng</th><th>Cổng</th><th>Danh tính EAP</th><th>Đổi trạng thái lúc</th><th /></tr></thead>
            <tbody>
              {ports.map((p) => {
                const sta = Object.values(p.stations ?? {})[0]
                return (
                  <tr key={p.port}>
                    <td>{nameWithTech(names, p.host)}</td>
                    <td className="small">{ROLE[p.role] ?? p.role}</td>
                    <td className="small">{p.switch} · {p.port}{p.sdn && <span className="badge badge-primary" style={{ marginLeft: 6 }}>ONOS</span>}</td>
                    <td><StateBadge ok={!p.blocked}>{p.blocked ? 'Đang chặn' : 'Đã xác thực, mở'}</StateBadge></td>
                    <td className="mono small">{sta?.identity ?? (p.blocked ? '—' : p.identity)}</td>
                    <td className="small nowrap">{fmtTime(p.since * 1000)}</td>
                    <td className="row-actions nowrap">
                      <button type="button" className="btn btn-ghost btn-sm" disabled={!canControl || !!busy} onClick={() => act(p.host, 'logoff')}>
                        {busy === `${p.host}:logoff` ? '...' : 'Đăng xuất'}
                      </button>
                      <button type="button" className="btn btn-ghost btn-sm" disabled={!canControl || !!busy} onClick={() => act(p.host, 'logon')}>
                        {busy === `${p.host}:logon` ? '...' : 'Đăng nhập lại'}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState title="Không có cổng 802.1X" hint="Máy 802.1X khai báo dot1x='trusted' / 'rogue' trong file sơ đồ." />
      )}
      {events.length > 0 && (
        <div className="card-body">
          <h3 className="small">Lần đổi trạng thái gần nhất</h3>
          <ul className="small">
            {events.slice(0, 10).map((e) => (
              <li key={`${e.time}-${e.port}`}>{fmtTime(e.time * 1000)} · {nameWithTech(names, e.host)} ({e.port}): {e.event === 'authorized' ? 'xác thực thành công, mở cổng' : 'mất xác thực, chặn cổng'}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

// Trang Intent & chính sách › Bảo mật cổng
export default function PortSecurityPage() {
  const v = useNetworkView()
  const on = v.ready && !!v.liveData
  const [l2, reloadL2] = usePoll(getL2sec, on, 10000)
  const [d1, reloadD1] = usePoll(getDot1x, on, 5000)
  if (!v.ready) return <NetworkGate view={v} />
  const state = { data: l2.data && d1.data ? { l2: l2.data, d1: d1.data } : null, error: l2.error || d1.error }
  return (
    <LabFrame v={v} state={state} reload={() => { reloadL2(); reloadD1() }} what="Bảo mật cổng">
      {state.data && (
        <>
          <Dot1xCard data={state.data.d1} names={v.names} nodeIn={v.nodeIn} canControl={v.canControl} reload={reloadD1} />
          <L2Card data={state.data.l2} names={v.names} nodeIn={v.nodeIn} canControl={v.canControl} reload={reloadL2} />
          {state.data.l2.guard && <GuardCard guard={state.data.l2.guard} names={v.names} nodeIn={v.nodeIn} canControl={v.canControl} reload={reloadL2} />}
        </>
      )}
    </LabFrame>
  )
}
