import { countryOrder, WAN_STATE, wanSample } from '../../utils/sites'
import '../../styles/sites.css'

const W = 960
const BOX_W = 260
const BOX_H = 64
const ROW = 100
const TOP = 28
const PROV_W = 140
const PROV_H = 46
const PROVIDERS = [
  ['mpls', 'MPLS', 'Kênh thuê riêng'],
  ['internet', 'Internet', 'Băng rộng'],
  ['lte', 'LTE/4G', 'Di động dự phòng'],
]
const LED = { up: 'up', warn: 'warn', down: 'down', off: 'off' }

// Độ dày đường theo băng thông
const width = (cap) => (cap ? 1.25 + 1.4 * Math.log10(cap / 10 + 1) : 1.5)
// Cắt chuỗi dài, thêm …
const cut = (s, n) => (s && s.length > n ? `${s.slice(0, n - 1)}…` : s ?? '')

// Sắp chi nhánh theo quốc gia (nước có trụ sở trước), trụ sở trước, rồi theo mã
function order(sites) {
  const countries = countryOrder(sites)
  const rank = (c) => {
    const i = countries.indexOf(c)
    return i < 0 ? countries.length : i
  }
  return [...sites].sort((a, b) => rank(a.country) - rank(b.country) || (b.hub ? 1 : 0) - (a.hub ? 1 : 0) || a.code.localeCompare(b.code, 'vi', { numeric: true }))
}

// Bản đồ WAN: chi nhánh nối tới các nhà mạng
export default function WanMap({ sites, running, onOpen }) {
  const list = order(sites)
  const multi = new Set(list.map((s) => s.country).filter(Boolean)).size > 1
  const half = Math.ceil(list.length / 2)
  const cols = [list.slice(0, half), list.slice(half)]
  const rows = Math.max(1, cols[0].length, cols[1].length)
  const H = TOP + rows * ROW + 8
  const used = PROVIDERS.filter(([k]) => list.some((s) => s.wans?.includes(k)))
  const provY = Object.fromEntries(used.map(([k], i) => [k, TOP + ((H - TOP) * (i + 0.5)) / used.length - PROV_H / 2]))
  const cx = W / 2

  const boxes = cols.flatMap((col, c) =>
    col.map((s, r) => ({ s, c, x: c === 0 ? 16 : W - 16 - BOX_W, y: TOP + r * ROW + (ROW - BOX_H) / 2, first: r === 0 || col[r - 1].country !== s.country })),
  )
  const lines = boxes.flatMap(({ s, c, x, y }) =>
    (s.wan ?? []).filter((w) => provY[w.wan] != null).map((w) => {
      const x1 = c === 0 ? x + BOX_W : x
      const y1 = y + BOX_H / 2
      const x2 = c === 0 ? cx - PROV_W / 2 : cx + PROV_W / 2
      const y2 = provY[w.wan] + PROV_H / 2
      const state = running ? w.state : 'unknown'
      return { key: `${s.code}-${w.wan}`, d: `M${x1},${y1} L${x2},${y2}`, state, w, s }
    }),
  )
  const upCount = (k) => lines.filter((l) => l.w.wan === k && ['up', 'degraded'].includes(l.state)).length
  const total = (k) => lines.filter((l) => l.w.wan === k).length
  const key = (e, s) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onOpen?.(s.code)
    }
  }

  return (
    <>
      <svg className="wan-map" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Bản đồ WAN: các chi nhánh và đường WAN tới nhà cung cấp">
        {lines.map((l) => (
          <g key={l.key}>
            <path className={'wm-line ' + l.state} d={l.d} strokeWidth={width(l.w.capacity)} />
            <path className="wm-hit" d={l.d}>
              <title>{`${l.s.code} — ${l.w.label}: ${WAN_STATE[l.state]?.label ?? ''} · ${wanSample(l.w)}${l.w.capacity ? ` · ${l.w.capacity} Mbps` : ''}`}</title>
            </path>
          </g>
        ))}
        {used.map(([k, label, sub]) => (
          <g key={k} className="wm-provider" transform={`translate(${cx - PROV_W / 2},${provY[k]})`}>
            <rect width={PROV_W} height={PROV_H} rx={PROV_H / 2} />
            <text className="wm-code" x={PROV_W / 2} y={20} textAnchor="middle">{label}</text>
            <text className="wm-meta" x={PROV_W / 2} y={35} textAnchor="middle">{running ? `${upCount(k)}/${total(k)} đường lên` : sub}</text>
          </g>
        ))}
        {boxes.map(({ s, x, y, first, c }) => {
          const d = s.devices ?? {}
          const meta = [
            running && d.up != null ? `${d.up}/${d.total} thiết bị` : `${d.total ?? 0} thiết bị`,
            s.alerts?.open ? `${s.alerts.open} cảnh báo` : null,
            s.health?.score != null ? `${Math.round(s.health.score)} điểm` : null,
          ].filter(Boolean).join(' · ')
          return (
            <g key={s.code}>
              {multi && first && s.country && (
                <text className="wm-country" x={c === 0 ? x : x + BOX_W} y={y - 8} textAnchor={c === 0 ? 'start' : 'end'}>{s.country}</text>
              )}
              <g className={'wm-site' + (s.hub ? ' hub' : '')} transform={`translate(${x},${y})`} role="link" tabIndex={0}
                aria-label={`${s.code} ${s.name}: ${s.status_label}`} onClick={() => onOpen?.(s.code)} onKeyDown={(e) => key(e, s)}>
                <title>{`${s.code} · ${s.name} — ${s.status_label}${s.issues?.length ? `: ${s.issues.join('; ')}` : ''}`}</title>
                <rect className="wm-box" width={BOX_W} height={BOX_H} rx={8} />
                <rect className={'wm-led ' + (LED[s.status] ?? 'off')} x={14} y={15} width={8} height={8} />
                <text className="wm-code" x={30} y={23}>{s.code}</text>
                <text className="wm-sub" x={30 + s.code.length * 9 + 8} y={23}>{cut(s.city || s.kind_label, 22)}</text>
                <text className="wm-sub" x={14} y={41}>{cut(s.name, 32)}</text>
                <text className="wm-meta" x={14} y={56}>{meta}</text>
              </g>
            </g>
          )
        })}
      </svg>
      <div className="wan-legend" aria-hidden="true">
        {[['up', 'Đường đang lên (độ dày theo băng thông)'], ['degraded', 'Kém: mất gói cao'], ['down', 'Mất'], ['unknown', running ? 'Chưa đo' : 'Chưa chạy mạng']].map(([k, label]) => (
          <span key={k}>
            <svg width="28" height="8"><path className={'wm-line ' + k} d="M2,4 L26,4" strokeWidth={2} /></svg>
            {label}
          </span>
        ))}
        <span><svg width="10" height="10"><rect className="wm-led up" width="8" height="8" y="1" /></svg>Chi nhánh tốt</span>
        <span><svg width="10" height="10"><rect className="wm-led warn" width="8" height="8" y="1" /></svg>Cần chú ý</span>
        <span><svg width="10" height="10"><rect className="wm-led down" width="8" height="8" y="1" /></svg>Mất kết nối</span>
      </div>
    </>
  )
}
