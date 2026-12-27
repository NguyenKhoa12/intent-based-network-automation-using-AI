const LINE = '#323942'
const NODE = '#1b1f25'
const EDGE = '#3d4550'
const LABEL = '#7d8591'
const PANEL = '#121417'
const UP = '#36c46f'
const DOWN = '#f0484d'

const CORE = [{ id: 'core1', x: 236, y: 64 }, { id: 'core2', x: 404, y: 64 }]
const DIST = [{ id: 'dist1', x: 160, y: 176 }, { id: 'dist2', x: 480, y: 176 }]
const ACCESS = [
  { id: 'acc1', x: 96, y: 288, up: 'dist1' },
  { id: 'acc2', x: 240, y: 288, up: 'dist1' },
  { id: 'acc3', x: 400, y: 288, up: 'dist2' },
  { id: 'acc4', x: 544, y: 288, up: 'dist2' },
]
const HOSTS = ACCESS.flatMap((a, i) => [-28, 28].map((dx, j) => ({ x: a.x + dx, y: 396, acc: a, down: i === 3 && j === 1 })))

// Hộp thiết bị: nền tối, viền mảnh, đèn vuông ở góc phải, tên kỹ thuật bên dưới
function Box({ x, y, w, h, label, led = UP }) {
  return (
    <g>
      <rect x={x - w / 2} y={y - h / 2} width={w} height={h} rx="4" fill={NODE} stroke={EDGE} />
      <rect x={x + w / 2 - 12} y={y - 3} width="6" height="6" rx="1" fill={led} />
      {[0, 1, 2].map((k) => (
        <rect key={k} x={x - w / 2 + 8 + k * 9} y={y - 2} width="6" height="4" rx="1" fill={EDGE} />
      ))}
      {label && (
        <text x={x} y={y + h / 2 + 16} textAnchor="middle" fill={LABEL} fontSize="11" fontFamily="'IBM Plex Mono', monospace"
          stroke={PANEL} strokeWidth="4" paintOrder="stroke">
          {label}
        </text>
      )}
    </g>
  )
}

// Hình minh họa sơ đồ mạng ở trang đăng nhập
export default function TopologyGraphic() {
  const at = (id) => [...CORE, ...DIST].find((n) => n.id === id)
  return (
    <svg className="topo-graphic" viewBox="0 0 640 440" role="presentation">
      <g stroke={LINE} strokeWidth="1.5" fill="none">
        <line x1={CORE[0].x} y1={CORE[0].y} x2={CORE[1].x} y2={CORE[1].y} />
        {CORE.flatMap((c) => DIST.map((d) => <line key={c.id + d.id} x1={c.x} y1={c.y} x2={d.x} y2={d.y} />))}
        {ACCESS.map((a) => {
          const d = at(a.up)
          return <line key={a.id} x1={d.x} y1={d.y} x2={a.x} y2={a.y} />
        })}
        {HOSTS.map((h, i) => (
          <line key={i} x1={h.acc.x} y1={h.acc.y} x2={h.x} y2={h.y} stroke={h.down ? DOWN : LINE} strokeDasharray={h.down ? '4 4' : undefined} />
        ))}
      </g>
      {CORE.map((n) => <Box key={n.id} x={n.x} y={n.y} w={96} h={28} label={n.id} />)}
      {DIST.map((n) => <Box key={n.id} x={n.x} y={n.y} w={88} h={26} label={n.id} />)}
      {ACCESS.map((n) => <Box key={n.id} x={n.x} y={n.y} w={80} h={24} label={n.id} />)}
      {HOSTS.map((h, i) => (
        <g key={i}>
          <rect x={h.x - 13} y={h.y - 10} width="26" height="18" rx="3" fill={NODE} stroke={EDGE} />
          <rect x={h.x - 3} y={h.y - 3} width="6" height="6" rx="1" fill={h.down ? DOWN : UP} />
        </g>
      ))}
    </svg>
  )
}
