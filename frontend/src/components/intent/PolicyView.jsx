const WAN = { mpls: 'MPLS', internet: 'Internet', lte: 'LTE' }
const PRIORITY = { high: 'ưu tiên cao', low: 'ưu tiên thấp' }
// Chuỗi mô tả một phía của luật (dải hoặc danh sách máy)
const side = (s) => s.net ?? (s.hosts?.length ? s.hosts.join(', ') : '?')
// Chuỗi mô tả luật QoS
const qosText = (q) => [q.rate && `tối đa ${q.rate} Mbps mỗi chiều`, q.min && `bảo đảm ${q.min} Mbps`, PRIORITY[q.priority]].filter(Boolean).join(', ')

// Chính sách đã dịch từ intent: phân đoạn, ACL, WAN, định tuyến, QoS
export function PolicyView({ policy }) {
  if (!policy) return <p className="muted small">Chưa có chính sách.</p>
  const { segments = [], acl = [], wan = [], routes = [], qos = [], gw_acl: gwAcl = [] } = policy
  if (!segments.length && !acl.length && !wan.length && !routes.length && !qos.length && !gwAcl.length) {
    return <p className="muted small">Không có chính sách nào (mọi host ở LAN mặc định).</p>
  }
  return (
    <ul className="small" style={{ margin: '0 0 12px', paddingLeft: 18 }}>
      {segments.map((s) => (
        <li key={`s${s.intent}`}>
          <b>{s.kind === 'lan' ? `LAN ${s.name}` : `VLAN ${s.vlan}${s.name ? ` (${s.name})` : ''}`}</b>
          {s.kind === 'lan' && <> · {s.subnet} · VLAN {s.vlan}</>}: {s.members.join(', ') || 'chưa có host'}
          {s.new_switch && <> · switch mới {s.new_switch} → {s.uplink}</>}
          {s.new_hosts?.length > 0 && <> · host mới {s.new_hosts.join(', ')}</>}
          <span className="muted"> — intent #{s.intent}</span>
        </li>
      ))}
      {acl.map((a) => (
        <li key={`a${a.intent}`}>
          <b>Chặn</b> {a.src} ↔ {a.dst} (cả hai chiều)<span className="muted"> — intent #{a.intent}</span>
        </li>
      ))}
      {routes.map((r) => (
        <li key={`r${r.intent}`}>
          <b>Định tuyến</b>{' '}
          {r.mode === 'proxy_arp'
            ? <>{(r.vlans ?? []).map((v) => `VLAN ${v} (${(r.members?.[v] ?? []).join(', ')})`).join(' ↔ ')} · proxy ARP trên router</>
            : r.lans.map((n) => `LAN ${n} (gateway ${r.gateways?.[n] ?? '?'})`).join(' ↔ ')}
          <span className="muted"> — intent #{r.intent}</span>
        </li>
      ))}
      {gwAcl.map((a) => (
        <li key={`g${a.intent}`}>
          <b>ACL gateway</b> chặn {side(a.src)} → {side(a.dst)} mở kết nối ({a.service ?? 'mọi lưu lượng'}, một chiều)
          <span className="muted"> — intent #{a.intent}</span>
        </li>
      ))}
      {qos.map((q) => (
        <li key={`q${q.intent}`}>
          <b>QoS</b> {q.hosts.join(', ')}: {qosText(q)}<span className="muted"> — intent #{q.intent}</span>
        </li>
      ))}
      {wan.map((w) => (
        <li key={`w${w.intent}`}>
          <b>Chọn đường</b> {w.app} ({scopeOf(w)}): {w.balance?.length ? `chia tải ${[w.preferred, ...w.balance].map((x) => WAN[x] ?? x).join(' + ')}` : `ưu tiên ${WAN[w.preferred] ?? w.preferred}`}
          {w.fallback && <>, dự phòng {WAN[w.fallback] ?? w.fallback}</>}
          {w.sla && <> · SLA trễ ≤ {w.sla.latency} ms, jitter ≤ {w.sla.jitter} ms, mất gói ≤ {w.sla.loss}%</>}
          <span className="muted"> — intent #{w.intent}</span>
        </li>
      ))}
    </ul>
  )
}

// Phạm vi của một chính sách SD-WAN đã dịch: chi nhánh với trụ sở, hai site, giữa các chi nhánh, giữa mọi site
function scopeOf(w) {
  if (w.peer === 'branches') return w.site ? `${w.site} ↔ các chi nhánh khác` : 'giữa các chi nhánh'
  if (w.peer === 'all') return w.site ? `${w.site} ↔ mọi site khác` : 'giữa mọi site'
  return `${w.site || 'mọi chi nhánh'} ↔ ${w.peer || 'trụ sở'}`
}

// Các thay đổi trên mạng của kế hoạch (thêm / bỏ)
export function PlanChanges({ plan }) {
  const add = plan?.add ?? []
  const remove = plan?.remove ?? []
  if (!add.length && !remove.length) return <p className="muted small">Mạng không thay đổi gì (ví dụ chỉ đổi câu chữ, hoặc intent đang tắt).</p>
  return (
    <ul className="small" style={{ margin: '0 0 12px', paddingLeft: 18 }}>
      {add.map((x, i) => <li key={`a${i}`} style={{ color: 'var(--success)' }}>+ {x.text} <span className="muted">(intent #{x.intent})</span></li>)}
      {remove.map((x, i) => <li key={`r${i}`} style={{ color: 'var(--danger)' }}>− {x.text} <span className="muted">(intent #{x.intent})</span></li>)}
    </ul>
  )
}
