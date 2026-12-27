import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import Modal from '../../components/ui/Modal'
import ConfirmModal from '../../components/ui/ConfirmModal'
import CodeBlock from '../../components/ui/CodeBlock'
import EmptyState from '../../components/ui/EmptyState'
import Fold from '../../components/ui/Fold'
import FixSuggestions from '../../components/intent/FixSuggestions'
import Icon from '../../components/ui/Icon'
import { toast } from '../../components/ui/toast'
import { checkReach, createIntent, deleteIntent, INTENT_STATUS, pendingNote, previewIntent, refreshIntents, updateIntent } from '../../api/intents'
import { netLink } from '../../config/site'
import { liveHostPorts, liveTrunks, useLive } from '../../api/useLive'
import { useNetworkNodes } from '../../api/useNetworkNodes'
import { LanForm } from '../../components/intent/LanForm'
import { emptyLan, hostSort, lanSentence } from '../../utils/lan'
import { useTheme } from '../../theme/theme'
import { day0Color, LAN_COLOR, tint, vlanColorMap } from '../../config/vlanColors'
import { day0Sites } from '../../utils/day0'
import { useScope } from '../../data/scope'
import { networkTitle } from '../../utils/format'

const NAME = /^[^\s,;.]*$/
// Câu intent tạo VLAN từ form
const vlanSentence = (v) => `Tạo VLAN ${v.vlanId}${v.name ? ` tên ${v.name}` : ''} cho ${[...v.members].sort(hostSort).join(', ')}`
// Đề xuất cách sửa dùng được trong hộp biểu mẫu loại type: cùng loại, sửa chính intent đang nhập
const formFixes = (preview, type) => {
  const all = preview?.fixes ?? []
  const ok = all.filter((x) => x.type === type && x.op === 'same')
  return { fixes: ok, other: all.filter((x) => !ok.includes(x)) }
}

// Trạng thái chung từ trạng thái các intent tạo ra VLAN
function groupStatus(statuses) {
  if (statuses.includes('failed')) return 'failed'
  if (statuses.every((s) => s === 'applied')) return 'applied'
  if (statuses.every((s) => s === 'disabled')) return 'disabled'
  return 'not_applied'
}

// Hộp tạo / sửa VLAN
function VlanModal({ vlan, intent, network, hosts, onClose, onSaved }) {
  const [f, setF] = useState({
    vlanId: vlan ? String(vlan.vlanId) : '',
    name: vlan?.name ?? '',
    members: vlan ? [...vlan.members] : [],
  })
  const [extra, setExtra] = useState('')
  const [preview, setPreview] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const all = [...new Set([...hosts, ...f.members])].sort(hostSort)
  const change = (patch) => { setF({ ...f, ...patch }); setPreview(null); setError('') }
  const toggle = (h) => change({ members: f.members.includes(h) ? f.members.filter((x) => x !== h) : [...f.members, h] })
  const addExtra = () => {
    const h = extra.trim().toLowerCase()
    if (/^h\d{1,3}$/.test(h) && !f.members.includes(h)) change({ members: [...f.members, h] })
    setExtra('')
  }
  const sentence = vlanSentence(f)

  const applyFix = async (fix) => {
    const next = { vlanId: String(fix.params.vlan_id), name: fix.params.name ?? '', members: [...fix.params.hosts] }
    setF(next)
    setError('')
    setBusy(true)
    try {
      setPreview(await previewIntent(vlanSentence(next), network, intent?.id))
    } catch (e) {
      setError(e.message)
    }
    setBusy(false)
  }

  const doPreview = async () => {
    if (!f.vlanId || !f.members.length) return setError('Cần VLAN ID và ít nhất một host.')
    if (!NAME.test(f.name)) return setError('Tên VLAN viết liền, không dấu cách, dấu phẩy hay dấu chấm (ví dụ KeToan).')
    setBusy(true)
    try {
      setPreview(await previewIntent(sentence, network, intent?.id))
    } catch (e) {
      setError(e.message)
    }
    setBusy(false)
  }

  const save = async () => {
    setBusy(true)
    try {
      const r = intent ? await updateIntent(intent.id, network, { text: sentence }) : await createIntent(sentence, network, true)
      onSaved({ title: intent ? `Đã sửa VLAN ${f.vlanId}` : `Đã tạo VLAN ${f.vlanId}`, ...r })
      onClose()
    } catch (e) {
      setError(e.message)
    }
    setBusy(false)
  }

  return (
    <Modal title={vlan ? `Sửa VLAN ${vlan.vlanId}` : 'Tạo VLAN'} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); if (preview && !preview.errors.length) save(); else doPreview() }}>
        <div className="modal-body">
          <div className="form-grid">
            <div className="field"><label htmlFor="vl-id">VLAN ID (2–4094, trừ 4000)</label><input id="vl-id" className="input" type="number" min="2" max="4094" value={f.vlanId} onChange={(e) => change({ vlanId: e.target.value })} required autoFocus /></div>
            <div className="field"><label htmlFor="vl-name">Tên (viết liền)</label><input id="vl-name" className="input" value={f.name} onChange={(e) => change({ name: e.target.value.trim() })} placeholder="KeToan" /></div>
          </div>
          <div className="field">
            <label>Thành viên — cổng switch nối tới host thành cổng access của VLAN</label>
            <div className="chips">
              {all.map((h) => (
                <button type="button" key={h} className={'chip' + (f.members.includes(h) ? ' on' : '')} aria-pressed={f.members.includes(h)} onClick={() => toggle(h)}>{h}</button>
              ))}
              {all.length === 0 && <span className="muted small">Chưa có mạng đang chạy — nhập tên host bên dưới.</span>}
            </div>
            <div className="inline-fields">
              <input className="input" style={{ flex: 1 }} value={extra} onChange={(e) => setExtra(e.target.value)} placeholder="Thêm host khác, ví dụ h5" aria-label="Thêm host" onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addExtra() } }} />
              <button type="button" className="btn btn-ghost" onClick={addExtra}>Thêm</button>
            </div>
          </div>
          <p className="small muted">Câu intent tương ứng: <b>{sentence}</b></p>
          {error && <div className="msg msg-error mt">{error}</div>}
          {preview && (
            <div className="mt">
              {preview.errors.map((m) => <div key={m} className="msg msg-error">{m}</div>)}
              {preview.errors.length > 0 && <FixSuggestions {...formFixes(preview, 'vlan')} network={network} onUse={applyFix} disabled={busy} />}
              {preview.warnings.map((m) => <div key={m} className="msg msg-warning">{m}</div>)}
              <h4 style={{ margin: '10px 0 8px' }}>Lệnh sẽ chạy trên switch</h4>
              <CodeBlock lines={preview.commands} />
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          {preview && !preview.errors.length ? (
            <button type="submit" className="btn" disabled={busy}>{busy ? 'Đang áp dụng...' : 'Lưu và áp dụng'}</button>
          ) : (
            <button type="submit" className="btn" disabled={busy}>{busy ? 'Đang kiểm tra...' : 'Kiểm tra'}</button>
          )}
        </div>
      </form>
    </Modal>
  )
}

// Hộp tạo / sửa LAN
function LanModal({ lan, intent, network, hosts, switches, onClose, onSaved }) {
  const [f, setF] = useState(
    lan
      ? { name: lan.name, subnet: lan.subnet, vlanId: String(lan.vlanId), hosts: lan.members.filter((h) => !lan.newHosts.includes(h)), newHosts: String(lan.newHosts.length), newSwitch: !!lan.newSwitch, switch: lan.switch ?? '' }
      : emptyLan(),
  )
  const [preview, setPreview] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const sentence = lanSentence(f)
  const change = (next) => { setF(next); setPreview(null); setError('') }

  const applyFix = async (fix) => {
    const p = fix.params
    const next = { name: p.name, subnet: p.subnet, vlanId: String(p.vlan_id ?? ''), hosts: [...p.hosts], newHosts: String(p.new_hosts ?? 0), newSwitch: !!p.new_switch, switch: p.switch ?? '' }
    setF(next)
    setError('')
    setBusy(true)
    try {
      setPreview(await previewIntent(lanSentence(next), network, intent?.id))
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }

  const submit = async (e) => {
    e.preventDefault()
    if (!sentence) return setError('Cần tên LAN (viết liền), dải IP và ít nhất một host (có sẵn hoặc mới).')
    setBusy(true)
    try {
      if (preview && !preview.errors.length) {
        const r = intent ? await updateIntent(intent.id, network, { text: sentence }) : await createIntent(sentence, network, true)
        onSaved({ title: intent ? `Đã sửa LAN ${f.name}` : `Đã tạo LAN ${f.name}`, ...r })
        onClose()
      } else {
        setPreview(await previewIntent(sentence, network, intent?.id))
      }
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }

  return (
    <Modal title={lan ? `Sửa LAN ${lan.name}` : 'Tạo LAN'} onClose={onClose} wide>
      <form onSubmit={submit}>
        <div className="modal-body">
          <LanForm value={f} onChange={change} hosts={hosts} switches={switches} />
          <p className="small muted">Câu intent tương ứng: <b>{sentence || '—'}</b></p>
          {error && <div className="msg msg-error mt">{error}</div>}
          {preview && (
            <div className="mt">
              {preview.errors.map((m) => <div key={m} className="msg msg-error">{m}</div>)}
              {preview.errors.length > 0 && <FixSuggestions {...formFixes(preview, 'lan')} network={network} onUse={applyFix} disabled={busy} />}
              {preview.warnings.map((m) => <div key={m} className="msg msg-warning">{m}</div>)}
              <h4 style={{ margin: '10px 0 8px' }}>Các bước sẽ làm trên mạng</h4>
              <CodeBlock lines={preview.commands} />
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn" disabled={busy}>
            {busy ? 'Đang xử lý...' : preview && !preview.errors.length ? 'Lưu và áp dụng' : 'Kiểm tra'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

// Hộp chặn truy cập giữa hai máy
function BlockModal({ network, hosts, onClose, onSaved }) {
  const [a, setA] = useState('')
  const [b, setB] = useState('')
  const [preview, setPreview] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const sentence = `Chặn ${a} truy cập ${b}`
  const pick = (setter) => (e) => { setter(e.target.value); setPreview(null); setError('') }

  const submit = async (e) => {
    e.preventDefault()
    if (!a || !b || a === b) return setError('Chọn hai host khác nhau.')
    setBusy(true)
    try {
      if (preview && !preview.errors.length) {
        const r = await createIntent(sentence, network, true)
        onSaved({ title: `Đã thêm quy tắc chặn ${a} ↔ ${b}`, ...r })
        onClose()
      } else {
        setPreview(await previewIntent(sentence, network))
      }
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }

  return (
    <Modal title="Thêm quy tắc chặn trong LAN" onClose={onClose} wide>
      <form onSubmit={submit}>
        <div className="modal-body">
          <div className="form-grid">
            <div className="field">
              <label htmlFor="bl-a">Host</label>
              <select id="bl-a" className="input" value={a} onChange={pick(setA)} required autoFocus>
                <option value="">Chọn host</option>
                {hosts.map((h) => <option key={h}>{h}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="bl-b">Không được liên lạc với</label>
              <select id="bl-b" className="input" value={b} onChange={pick(setB)} required>
                <option value="">Chọn host</option>
                {hosts.map((h) => <option key={h}>{h}</option>)}
              </select>
            </div>
          </div>
          <p className="small muted">Chặn cả hai chiều bằng flow drop ở switch nối tới hai host. Câu intent: <b>{a && b ? sentence : '—'}</b></p>
          {error && <div className="msg msg-error mt">{error}</div>}
          {preview && (
            <div className="mt">
              {preview.errors.map((m) => <div key={m} className="msg msg-error">{m}</div>)}
              {preview.warnings.map((m) => <div key={m} className="msg msg-warning">{m}</div>)}
              <h4 style={{ margin: '10px 0 8px' }}>Lệnh sẽ chạy trên switch</h4>
              <CodeBlock lines={preview.commands} />
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn" disabled={busy}>
            {busy ? 'Đang xử lý...' : preview && !preview.errors.length ? 'Lưu và áp dụng' : 'Kiểm tra'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

// Thẻ một phân đoạn (VLAN / LAN)
function Segment({ color, title, name, desc, hosts, ports, missing, status, actions, addresses }) {
  const st = status && INTENT_STATUS[status]
  return (
    <div className="segment" style={{ '--seg': color, '--seg-tint': tint(color) }}>
      <div className="segment-head">
        <div className="segment-title">
          <span className="seg-swatch" aria-hidden="true" />
          {title}
          {name && <span className="segment-name" title={name}>· {name}</span>}
        </div>
        {st && <span className={'badge ' + st.badge}>{st.label}</span>}
      </div>
      <div className="segment-desc">{desc}</div>
      {hosts.length ? (
        <div className="chips">
          {hosts.map((h) => (
            <span key={h} className="host-chip" title={missing?.includes(h) ? 'Không có trong mạng đang chạy' : undefined}>
              {h}{missing?.includes(h) && ' ?'}
              {addresses?.[h] && <small>{addresses[h].split('/')[0]}</small>}
              {ports[h] && <small>{ports[h].port}</small>}
            </span>
          ))}
        </div>
      ) : (
        <span className="muted small">Không có host nào.</span>
      )}
      {actions && <div className="segment-actions">{actions}</div>}
    </div>
  )
}

// Mô tả một phân đoạn dựng sẵn: tag, dải, gateway (IP ảo VRRP nếu site có router dự phòng)
function zoneDesc(z, s) {
  const l3 = z.routed && s.cores?.length
  const gw = l3 ? `gateway ${z.vip} (SVI trên switch lõi lớp 3, IP ảo VRRP: ${s.cores[0]} chính${s.cores[1] ? `, ${s.cores[1]} dự phòng` : ''})`
    : z.vip ? `gateway ${z.vip} (IP ảo VRRP: ${s.router} chính${s.backup ? `, ${s.backup} dự phòng` : ''})` : `gateway ${z.gw} trên ${s.router}`
  if (z.vlan != null) return `Cổng access tag=${z.vlan} · dải ${z.net} · ${gw}.`
  if (z.zone === 'lan') return `VLAN gốc (không gắn tag), dành cho hạ tầng · dải ${z.net} · ${gw}.`
  return `Cổng riêng ${z.dev} của ${s.router} · dải ${z.net} · ${gw}.`
}

// Số VLAN, số dải không gắn tag và số máy của một site (moved: máy đã sang LAN / VLAN của intent), hiện ở dòng thu gọn
function siteMeta(s, shown, moved) {
  const vlan = s.zones.filter((z) => z.vlan != null).length
  const lan = s.zones.length - vlan
  const hosts = [...s.zones, ...(s.flat ? [s.flat] : [])].reduce((a, z) => a + shown(z.hosts).length, 0)
  return [vlan && `${vlan} VLAN`, lan && `${lan} LAN`, s.flat && 'LAN phẳng', (hosts || !moved) && `${hosts} máy`, moved && `${moved} máy thuộc intent`].filter(Boolean).join(' · ')
}

// Phân đoạn dựng sẵn theo site: VLAN phòng ban, LAN nội bộ, Server Farm, DMZ và máy trong từng phân đoạn
function Day0Segments({ sites, skip, movedIn, ports, addresses, netParam }) {
  const nVlan = sites.reduce((a, s) => a + s.zones.filter((z) => z.vlan != null).length, 0)
  const model = (label) => /\(([^)]+)\)\s*$/.exec(label)?.[1] ?? ''
  const shown = (hosts) => hosts.filter((h) => !skip.has(h))
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Phân đoạn dựng sẵn theo site</h2>
          <p>
            Cấu hình nền của mạng (khai báo trong file topo, không phải intent): {nVlan} VLAN phòng ban trên {sites.filter((s) => s.zones.length).length} site.
            Máy khác phân đoạn liên lạc qua router site; được hay không do tường lửa vùng quyết định (xem Chính sách tường lửa của router),
            mở thêm bằng intent "Cho phép &lt;phòng ban&gt; truy cập &lt;phòng ban&gt;".
          </p>
        </div>
      </div>
      <div>
        {sites.map((s) => (
          <Fold key={s.router} title={<><b>{s.site}</b> · {s.label}</>} meta={siteMeta(s, shown, movedIn(s.site))}>
            <div className="day0-links small">
              <Link to={netLink('/network/devices', netParam, { device: s.router })}>Chính sách tường lửa của {s.router} →</Link>
              {s.cores?.length > 0 && <Link to={netLink('/network/devices', netParam, { device: s.cores[0] })}>ACL liên VLAN trên {s.cores[0]} →</Link>}
              {s.backup && <span className="badge">{s.backup} dự phòng</span>}
            </div>
            <div className="segment-grid">
              {s.zones.map((z) => (
                <Segment key={`${z.dev ?? ''}|${z.net}`} color={day0Color(z.vlan)} title={z.vlan != null ? `VLAN ${z.vlan}` : z.label}
                  name={z.vlan != null ? z.label : z.net} desc={zoneDesc(z, s)} hosts={shown(z.hosts)} ports={ports} addresses={addresses} />
              ))}
              {s.flat && (
                <Segment color={LAN_COLOR} title="LAN phẳng" name={s.flat.net} hosts={shown(s.flat.hosts)} ports={ports} addresses={addresses}
                  desc={`Không chia VLAN dựng sẵn: giữ mô hình ${model(s.label) || 'gốc'} để so sánh · dải ${s.flat.net} · gateway ${s.flat.gw} trên ${s.router}.`} />
              )}
            </div>
          </Fold>
        ))}
      </div>
    </div>
  )
}

// Câu kết luận từ kết quả máy chủ tính: ping hai chiều và các dịch vụ máy thứ nhất mở được tới máy thứ hai
function reachText(r) {
  const names = r.services.map((s) => s.label).join(', ')
  if (r.blocked) return { cls: 'msg-error', head: `${r.a} và ${r.b}: không liên lạc được.`, lines: [r.reason] }
  if (!r.ping) return { cls: 'msg-warning', head: `${r.a} không ping được ${r.b} nhưng dùng được dịch vụ.`, lines: [r.reason, `Dịch vụ ${r.a} mở được: ${names}.`] }
  return {
    cls: 'msg-success',
    head: `${r.a} → ${r.b}: thông.`,
    lines: [
      r.reason,
      r.all_services ? `Dịch vụ ${r.a} mở được: tất cả.` : r.services.length ? `Dịch vụ ${r.a} mở được: ${names}.` : `Chỉ ping được, ${r.a} không mở được dịch vụ nào.`,
      r.back ? `Chiều ngược lại ${r.b} → ${r.a} cũng thông.` : `${r.b} không tự mở kết nối sang ${r.a} được: ${r.back_reason}. Gói trả lời cho ${r.a} vẫn qua.`,
    ],
  }
}

// Kiểm tra nhanh hai máy có liên lạc được không, máy chủ tính theo cấu hình đang triển khai
function ReachCheck({ network, hosts }) {
  const [a, setA] = useState('')
  const [b, setB] = useState('')
  const [got, setGot] = useState(null)
  const ask = a && b && a !== b ? `${a}|${b}` : ''

  useEffect(() => {
    if (!ask) return undefined
    let live = true
    checkReach(network, ...ask.split('|')).then((r) => live && setGot({ ask, r }), (e) => live && setGot({ ask, error: e.message }))
    return () => { live = false }
  }, [ask, network])

  const cur = got?.ask === ask ? got : null
  const text = cur?.r ? reachText(cur.r) : null
  return (
    <div className="card">
      <div className="card-head"><div><h2>Kiểm tra liên lạc giữa 2 host</h2><p>Tính theo tường lửa vùng, VLAN / LAN và intent đang triển khai. Kiểm chứng thật bằng ping ở Intent & chính sách › Danh sách intent hoặc Giám sát › Kiểm tra kết nối</p></div></div>
      <div className="card-body">
        <div className="inline-fields">
          <select className="input" style={{ width: 160 }} value={a} onChange={(e) => setA(e.target.value)} aria-label="Host thứ nhất">
            <option value="">Từ host</option>
            {hosts.map((h) => <option key={h}>{h}</option>)}
          </select>
          <select className="input" style={{ width: 160 }} value={b} onChange={(e) => setB(e.target.value)} aria-label="Host thứ hai">
            <option value="">Tới host</option>
            {hosts.map((h) => <option key={h}>{h}</option>)}
          </select>
        </div>
        {ask && !cur && <p className="muted small mt">Đang tính...</p>}
        {cur?.error && <div className="msg msg-error mt">{cur.error}</div>}
        {text && (
          <div className={'msg mt ' + text.cls}>
            <b>{text.head}</b>
            {text.lines.map((l) => <div key={l} className="small">{l}</div>)}
          </div>
        )}
      </div>
    </div>
  )
}

// Danh sách phân đoạn và chặn truy cập
export default function SegmentsView({ section = 'segments', top, data, canWrite, onResult, netParam }) {
  const key = data?.network_key
  const isRunning = !!data?.is_running
  const nodes = useNetworkNodes(key, isRunning)
  const live = useLive()
  const scope = useScope()
  const theme = useTheme()
  const [editing, setEditing] = useState(null)
  const [lanEditing, setLanEditing] = useState(null)
  const [adding, setAdding] = useState(false)
  const [deleting, setDeleting] = useState(null)

  const vlans = data?.vlans ?? []
  const intents = data?.intents ?? []
  const blocks = intents.filter((i) => i.type === 'block' && i.enabled)
  const gatewayAcls = intents.filter((i) => i.type === 'acl')
  const routes = intents.filter((i) => i.type === 'route' && i.enabled)
  const routedText = (v) => {
    const peers = v.kind === 'lan'
      ? routes
        .filter((r) => r.params.lans.some((n) => n.toLowerCase() === v.name.toLowerCase()))
        .flatMap((r) => r.params.lans.filter((n) => n.toLowerCase() !== v.name.toLowerCase()).map((n) => `LAN ${n} (#${r.id})`))
      : routes
        .filter((r) => (r.params.vlans ?? []).includes(v.vlanId))
        .flatMap((r) => r.params.vlans.filter((x) => x !== v.vlanId).map((x) => `VLAN ${x} (#${r.id})`))
    return peers.length ? `Định tuyến với ${peers.join(', ')}; cách ly với phân đoạn khác.` : 'Cách ly với phân đoạn khác.'
  }
  const colors = vlanColorMap(vlans, theme)
  const ports = isRunning ? liveHostPorts(live) : {}
  const trunks = isRunning ? liveTrunks(live) : []
  const netHosts = nodes.hosts
  const knownHosts = [...new Set([...netHosts, ...vlans.flatMap((v) => v.members)])].sort(hostSort)
  const lanHosts = netHosts.filter((h) => !vlans.some((v) => v.members.includes(h)))
  const allDay0 = day0Sites(nodes.nodes)
  const day0 = allDay0.filter((s) => scope.inScope(s.site))
  const hasDay0 = allDay0.some((s) => s.zones.some((z) => z.vlan != null))
  const intentMembers = new Set(vlans.flatMap((v) => v.members))
  const addresses = Object.fromEntries((nodes.nodes ?? []).filter((n) => n.type === 'host' && n.ip).map((n) => [n.id, n.ip]))
  const nDay0Vlan = allDay0.reduce((a, s) => a + s.zones.filter((z) => z.vlan != null).length, 0)
  const net = data?.network ?? {}
  const addHosts = async (lan) => {
    try {
      const r = await createIntent(`Thêm 1 host mới vào LAN ${lan.name}`, key, true)
      saved({ title: `Đã thêm 1 host mới vào LAN ${lan.name}`, ...r })
    } catch (e) {
      toast(e.message, 'error')
    }
  }

  const saved = (r) => { onResult(r); toast(pendingNote(r) ?? r.title); refreshIntents() }
  const remove = async ({ label, ids }) => {
    try {
      let r
      for (const id of ids) r = await deleteIntent(id, key)
      onResult({ title: `Đã xóa ${label}`, ...r })
      toast(pendingNote(r) ?? `Đã xóa ${label}`)
    } catch (e) {
      toast(e.message, 'error')
    }
    refreshIntents()
  }

  const needNote = isRunning ? !['bridge', 'onos'].includes(net.switch) : !!data
  const runNote = (
    <>
      {data && !isRunning && <> <b>{networkTitle(data.network_label)}</b> chưa chạy nên cấu hình mới chỉ được lưu và tự áp dụng khi netlab-agent dựng xong mạng (xem <Link to={netLink('/system/lab', netParam)}>Hệ thống › Mạng mô phỏng</Link>).</>}
      {isRunning && !['bridge', 'onos'].includes(net.switch) && <> Mạng đang chạy ở chế độ OVS + controller: VLAN chỉ áp dụng được ở chế độ switch tự học hoặc OVS + ONOS.</>}
    </>
  )

  return (
    <div className="page">
      {top}
      {section === 'segments' ? (
        needNote && <div className="demo-note" role="note">{runNote}</div>
      ) : (
        <div className="demo-note" role="note">
          <b>Quy tắc chặn</b> ngăn hai host liên lạc với nhau kể cả khi cùng phân đoạn (flow drop ở switch nối tới hai host).
          <b> ACL trên router gateway</b> chặn một LAN / VLAN truy cập LAN / VLAN khác (có thể theo dịch vụ) khi các phân đoạn được
          định tuyến với nhau. Phân đoạn: <Link to={netLink('/policy/segments', netParam)}>Phân đoạn LAN/VLAN</Link>.
          {runNote}
        </div>
      )}

      {section === 'segments' && (
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Phân đoạn mạng — {data?.network_label ?? '...'}</h2>
            <p>
              {(() => {
                const nLan = vlans.filter((x) => x.kind === 'lan').length
                const seg = `${nLan} LAN riêng, ${vlans.length - nLan} VLAN`
                return `${netHosts.length} host trong mạng · ${hasDay0 ? `${nDay0Vlan} VLAN dựng sẵn · ` : ''}${seg}${isRunning ? ' · đang chạy' : ' · chưa chạy (hiện theo file topo)'}`
              })()}
            </p>
          </div>
          {canWrite && (
            <div className="page-actions">
              <button type="button" className="btn btn-sm" onClick={() => setLanEditing({})}><Icon name="plus" size={14} /> Tạo LAN</button>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing({})}><Icon name="plus" size={14} /> Tạo VLAN</button>
            </div>
          )}
        </div>
        <Fold title={hasDay0 ? 'LAN / VLAN tạo bằng intent' : 'Phân đoạn của mạng'} meta={data ? (vlans.length ? `${vlans.length} phân đoạn · ${intentMembers.size} máy` : 'chưa có') : ''}>
          {!data ? (
            <EmptyState title="Đang tải..." />
          ) : (
            <div className="segment-grid">
              {!hasDay0 && (
                <Segment
                  color={LAN_COLOR}
                  title="LAN mặc định"
                  desc="Không gắn VLAN (untagged). Các host ở đây liên lạc được với nhau."
                  hosts={lanHosts}
                  ports={ports}
                />
              )}
              {hasDay0 && !vlans.length && <span className="muted small">Chưa có LAN / VLAN nào tạo bằng intent. Phân đoạn dựng sẵn của từng site ở bảng dưới.</span>}
              {vlans.map((v) => {
                const missing = netHosts.length ? v.members.filter((h) => !netHosts.includes(h) && (isRunning || !(v.newHosts ?? []).includes(h))) : []
                if (v.kind === 'lan') {
                  const where = v.newSwitch ? `switch mới ${v.newSwitch} nối lên ${v.switch}` : v.newHosts.length ? `host mới nối vào ${v.switch}` : ''
                  return (
                    <Segment
                      key={v.vlanId}
                      color={colors.get(v.vlanId)}
                      title={`LAN ${v.name}`}
                      name={v.subnet}
                      desc={`Dải IP riêng, VLAN ${v.vlanId}${v.vni ? ` · VNI ${v.vni}` : ''}${where ? ` · ${where}` : ''}. ${routedText(v)} Intent ${v.intentIds.map((id) => `#${id}`).join(', ')}.`}
                      hosts={v.members}
                      addresses={v.addresses}
                      ports={ports}
                      missing={missing}
                      status={groupStatus(v.statuses)}
                      actions={
                        canWrite && (
                          <>
                            {(v.newSwitch || v.switch) && (
                              <button type="button" className="btn btn-ghost btn-sm" onClick={() => addHosts(v)} title="Tạo thêm 1 host mới trong LAN này">
                                <Icon name="plus" size={14} /> Host mới
                              </button>
                            )}
                            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setLanEditing(v)}><Icon name="edit" size={14} /> Sửa</button>
                            <button type="button" className="btn btn-ghost btn-danger btn-sm" onClick={() => setDeleting({ label: `LAN ${v.name}`, ids: v.intentIds, message: `Xóa LAN ${v.name} (${v.subnet})? ${[...v.newHosts, v.newSwitch].filter(Boolean).join(', ') || 'Không có thiết bị mới nào'} sẽ bị gỡ khỏi mạng; host có sẵn trở về IP ban đầu.` })}>
                              <Icon name="trash" size={14} /> Xóa
                            </button>
                          </>
                        )
                      }
                    />
                  )
                }
                return (
                  <Segment
                    key={v.vlanId}
                    color={colors.get(v.vlanId)}
                    title={`VLAN ${v.vlanId}`}
                    name={v.name}
                    desc={`Cổng access tag=${v.vlanId}${v.vni ? ` · VNI ${v.vni}` : ''}. Cách ly với LAN mặc định và các VLAN khác. Intent ${v.intentIds.map((id) => `#${id}`).join(', ')}.`}
                    hosts={v.members}
                    ports={ports}
                    missing={missing}
                    status={groupStatus(v.statuses)}
                    actions={
                      canWrite && (
                        <>
                          <button type="button" className="btn btn-ghost btn-sm" disabled={v.intentIds.length > 1} title={v.intentIds.length > 1 ? 'VLAN tạo từ nhiều intent: sửa ở Intent & chính sách › Danh sách intent' : undefined} onClick={() => setEditing(v)}>
                            <Icon name="edit" size={14} /> Sửa
                          </button>
                          <button type="button" className="btn btn-ghost btn-danger btn-sm" onClick={() => setDeleting({ label: `VLAN ${v.vlanId}`, ids: v.intentIds, message: `Xóa VLAN ${v.vlanId}${v.name ? ` (${v.name})` : ''}? Các host thành viên sẽ về LAN mặc định.` })}>
                            <Icon name="trash" size={14} /> Xóa
                          </button>
                        </>
                      )
                    }
                  />
                )
              })}
            </div>
          )}
          {isRunning && (
            <p className="small muted mt">
              <b>Trunk</b> ({trunks.length} liên kết giữa các switch): {trunks.map((t) => `${t.source}↔${t.target}`).join(', ') || 'không có'}. Mỗi
              trunk chỉ mang VLAN cần đi qua nó (VLAN có host ở hai phía, kể cả đường dự phòng của STP), hệ thống tự tính khi áp dụng intent; xem
              danh sách thật ở màn hình thiết bị của switch (Hạ tầng › Thiết bị).
            </p>
          )}
        </Fold>
      </div>
      )}

      {section === 'segments' && hasDay0 && (
        <Day0Segments sites={day0} skip={intentMembers} movedIn={(site) => [...intentMembers].filter((h) => scope.nodeSites[h] === site).length} ports={ports} addresses={addresses} netParam={netParam} />
      )}

      {section === 'access' && (
      <>
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Quy tắc chặn trong LAN (ACL)</h2>
            <p>Chặn hai host liên lạc với nhau kể cả khi cùng phân đoạn. Áp dụng bằng flow drop ở switch nối tới hai host.</p>
          </div>
          {canWrite && <button type="button" className="btn btn-sm" onClick={() => setAdding(true)}><Icon name="plus" size={14} /> Thêm quy tắc chặn</button>}
        </div>
        {blocks.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Quy tắc</th><th>Phân đoạn</th><th>Intent</th><th>Trạng thái</th><th /></tr></thead>
              <tbody>
                {blocks.map((b) => {
                  const va = vlans.find((v) => v.members.includes(b.params.src))
                  const vb = vlans.find((v) => v.members.includes(b.params.dst))
                  const seg = (v) => (!v ? 'LAN mặc định' : v.kind === 'lan' ? `LAN ${v.name}` : `VLAN ${v.vlanId}`)
                  const st = INTENT_STATUS[b.status]
                  return (
                    <tr key={b.id}>
                      <td><Icon name="shield" size={14} /> <b>{b.params.src}</b> ⇸ <b>{b.params.dst}</b> <span className="muted small">(cả hai chiều)</span></td>
                      <td className="small">{va?.vlanId === vb?.vlanId ? seg(va) : `${seg(va)} / ${seg(vb)} (vốn đã cách ly)`}</td>
                      <td className="small">#{b.id}</td>
                      <td><span className={'badge ' + st.badge} title={b.message || undefined}>{st.label}</span></td>
                      <td className="row-actions">
                        <button type="button" className="icon-btn danger" title="Xóa quy tắc" aria-label="Xóa quy tắc" disabled={!canWrite} onClick={() => setDeleting({ label: `quy tắc chặn ${b.params.src} ↔ ${b.params.dst}`, ids: [b.id], message: `Bỏ chặn ${b.params.src} ↔ ${b.params.dst} (intent #${b.id})?` })}>
                          <Icon name="trash" size={16} />
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState title="Chưa có quy tắc chặn" hint="Mọi host cùng phân đoạn đang liên lạc được với nhau." />
        )}
      </div>

      <div className="card">
        <div className="card-head">
          <div>
            <h2>ACL trên router gateway</h2>
            <p>Chặn một LAN / VLAN truy cập LAN / VLAN khác (có thể theo dịch vụ: web, SSH, ping...) khi các phân đoạn được định tuyến với nhau.</p>
          </div>
          {canWrite && <Link className="btn btn-ghost btn-sm" to={netLink('/policy/create', netParam)}><Icon name="plus" size={14} /> Thêm bằng intent</Link>}
        </div>
        {gatewayAcls.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Quy tắc</th><th>Câu intent</th><th>Intent</th><th>Trạng thái</th><th /></tr></thead>
              <tbody>
                {gatewayAcls.map((a) => {
                  const st = INTENT_STATUS[a.status]
                  return (
                    <tr key={a.id}>
                      <td><Icon name="shield" size={14} /> {a.summary}</td>
                      <td className="small">{a.text}</td>
                      <td className="small">#{a.id}{!a.enabled && <span className="muted"> · đang tắt</span>}</td>
                      <td><span className={'badge ' + st.badge} title={a.message || undefined}>{st.label}</span></td>
                      <td className="row-actions">
                        <button type="button" className="icon-btn danger" title="Xóa quy tắc" aria-label="Xóa quy tắc" disabled={!canWrite} onClick={() => setDeleting({ label: `ACL #${a.id}`, ids: [a.id], message: `Bỏ ACL "${a.summary}" (intent #${a.id})?` })}>
                          <Icon name="trash" size={16} />
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState title="Chưa có ACL trên router gateway" hint="Ví dụ intent: Chặn LAN KeToan truy cập web của LAN NhanSu." />
        )}
      </div>

      <ReachCheck network={key} hosts={knownHosts} />
      </>
      )}

      {editing && (
        <VlanModal
          vlan={editing.vlanId ? editing : null}
          intent={editing.vlanId ? intents.find((i) => i.id === editing.intentIds[0]) : null}
          network={key}
          hosts={netHosts}
          onClose={() => setEditing(null)}
          onSaved={saved}
        />
      )}
      {lanEditing && (
        <LanModal
          lan={lanEditing.vlanId ? lanEditing : null}
          intent={lanEditing.vlanId ? intents.find((i) => i.id === lanEditing.intentIds[0]) : null}
          network={key}
          hosts={netHosts}
          switches={nodes.switches}
          onClose={() => setLanEditing(null)}
          onSaved={saved}
        />
      )}
      {adding && <BlockModal network={key} hosts={knownHosts.length ? knownHosts : ['h1', 'h2', 'h3', 'h4']} onClose={() => setAdding(false)} onSaved={saved} />}
      {deleting && (
        <ConfirmModal
          title={`Xóa ${deleting.label}`}
          message={`${deleting.message} Có thể khôi phục bằng cách quay lại phiên bản trước ở Quản lý thay đổi › Phiên bản cấu hình.`}
          onConfirm={() => remove(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}
    </div>
  )
}
