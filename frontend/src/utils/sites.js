import { fmtNum } from './format'

export const SITE_STATUS = {
  up: { label: 'Hoạt động tốt', led: 'dot dot-up', badge: 'badge-success' },
  warn: { label: 'Cần chú ý', led: 'dot dot-warn', badge: 'badge-warning' },
  down: { label: 'Mất kết nối', led: 'dot dot-down', badge: 'badge-danger' },
  off: { label: 'Chưa chạy mạng', led: 'dot', badge: '' },
}

export const WAN_STATE = {
  up: { label: 'Lên', badge: 'badge-success' },
  degraded: { label: 'Kém', badge: 'badge-warning' },
  down: { label: 'Mất', badge: 'badge-danger' },
  unknown: { label: 'Chưa đo', badge: '' },
}

export const HEALTH_LABELS = {
  devices: ['Thiết bị hoạt động', '%'],
  links: ['Liên kết hoạt động', '%'],
  reachability: ['Liên lạc giữa các host', '%'],
  controller: ['Switch nối controller', '%'],
  latency: ['Độ trễ (RTT)', 'ms'],
  jitter: ['Jitter', 'ms'],
  loss: ['Mất gói', '%'],
  mos: ['Chất lượng thoại', 'MOS'],
  utilization: ['Mức dùng băng thông', '%'],
  port_errors: ['Lỗi / rớt gói trên cổng', '%'],
  flaps: ['Liên kết chập chờn', 'lần'],
  wan_sla: ['Đường WAN đạt SLA', '%'],
  flows: ['Luồng nghiệp vụ', '%'],
  intent_compliance: ['Intent tuân thủ', '%'],
  cpu: ['CPU', '%'],
  memory: ['Bộ nhớ (RAM)', '%'],
}
export const HEALTH_STATUS = {
  good: { label: 'Tốt', cls: 'text-ok' },
  warn: { label: 'Cần chú ý', cls: 'text-warn' },
  bad: { label: 'Kém', cls: 'text-danger' },
  na: { label: 'Chưa đo', cls: 'muted' },
}

// "CN3 · TP. Hồ Chí Minh" (ngắn, cho ô chọn / nhãn); không có thành phố thì tên chi nhánh
export const siteShort = (s) => (s ? `${s.code} · ${s.city || s.name}` : '')

// Dòng phụ của chi nhánh: "TP. Hồ Chí Minh · Việt Nam"
export const siteWhere = (s) => [s?.city, s?.country].filter(Boolean).join(' · ')

// "1 router · 6 switch · 6 máy" (+ spine / VTEP của trung tâm dữ liệu)
export function deviceMix(d) {
  if (!d) return ''
  return [
    d.routers && `${d.routers} router`,
    d.fabric && `${d.fabric} spine / VTEP`,
    d.switches && `${d.switches} switch`,
    d.hosts && `${d.hosts} máy`,
  ].filter(Boolean).join(' · ')
}

// Số đo gần nhất của một đường WAN dạng chữ: "26 ms · jitter 1 ms · mất 0%"
export function wanSample(w) {
  const s = w?.last
  if (!s) return w?.state === 'down' ? 'Cổng WAN mất' : 'Chưa có số đo'
  if (!s.up) return 'Không ping được'
  const ms = (v) => (v == null ? '—' : `${fmtNum(v)} ms`)
  const avg = w.loss_1m != null && w.loss_1m !== (s.loss ?? 0) ? ` (1 phút: ${fmtNum(w.loss_1m)}%)` : ''
  return `${ms(s.latency)} · jitter ${ms(s.jitter)} · mất ${fmtNum(s.loss ?? 0)}%${avg}`
}

// Thứ tự quốc gia: nước có trụ sở trước, rồi theo thứ tự xuất hiện trong danh sách chi nhánh
export function countryOrder(sites) {
  const hub = sites.find((s) => s.hub)?.country
  const seen = [...new Set(sites.map((s) => s.country).filter(Boolean))]
  return hub ? [hub, ...seen.filter((c) => c !== hub)] : seen
}

// Nhóm chi nhánh theo quốc gia; chi nhánh chưa ghi quốc gia ở nhóm "Chưa ghi quốc gia"
export function byCountry(sites) {
  const groups = countryOrder(sites).map((c) => ({ key: c, label: c, rows: sites.filter((s) => s.country === c) }))
  const rest = sites.filter((s) => !s.country)
  if (rest.length) groups.push({ key: '_', label: 'Chưa ghi quốc gia', rows: rest })
  return groups.filter((g) => g.rows.length)
}

// Sơ đồ chỉ gồm thiết bị của các chi nhánh trong phạm vi
export function graphInScope(data, codes, nodeSites) {
  if (!data || !codes) return data
  const mine = new Set(data.nodes.filter((n) => codes.has(nodeSites[n.id])).map((n) => n.id))
  const shared = new Set()
  for (const l of data.links) {
    for (const [a, b] of [[l.source, l.target], [l.target, l.source]]) {
      if (mine.has(a) && !mine.has(b) && !nodeSites[b]) shared.add(b)
    }
  }
  const keep = new Set([...mine, ...shared])
  return { ...data, nodes: data.nodes.filter((n) => keep.has(n.id)), links: data.links.filter((l) => keep.has(l.source) && keep.has(l.target)) }
}
