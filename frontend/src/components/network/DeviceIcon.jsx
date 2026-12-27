const TOP = '#4aa3d4'
const FACE = '#1b78ad'
const SIDE = '#125a85'
const MARK = '#fff'
const SCREEN = '#dff1fb'

const SHAPES = {
  router: () => (
    <>
      <path d="M4 17v14c0 7.7 12.5 14 28 14s28-6.3 28-14V17z" fill={FACE} />
      <ellipse cx="32" cy="17" rx="28" ry="13" fill={TOP} />
      <g fill={MARK}>
        <path d="M9 15.5h10v-3l8 4.5-8 4.5v-3H9z" />
        <path d="M55 15.5H45v-3l-8 4.5 8 4.5v-3h10z" />
        <path d="M30.4 13.5V10h-3L32 5.5l4.6 4.5h-3v3.5z" />
        <path d="M30.4 20.5V24h-3l4.6 4.5 4.6-4.5h-3v-3.5z" />
      </g>
    </>
  ),
  l3switch: () => (
    <>
      <path d="M10 12l7-8h40l-7 8z" fill={TOP} />
      <path d="M50 12l7-8v32l-7 8z" fill={SIDE} />
      <path d="M10 12h40v32H10z" fill={FACE} />
      <g fill="none" stroke={MARK} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="30" cy="28" r="3.6" />
        {[0, 45, 90, 135, 180, 225, 270, 315].map((a) => (
          <path key={a} d="M36 28h6.5m-2.8-2.4l2.8 2.4-2.8 2.4" transform={`rotate(${a} 30 28)`} />
        ))}
      </g>
    </>
  ),
  switch: () => (
    <>
      <path d="M4 22l10-12h46L50 22z" fill={TOP} />
      <path d="M50 22l10-12v16L50 38z" fill={SIDE} />
      <path d="M4 22h46v16H4z" fill={FACE} />
      <g fill={MARK} transform="translate(4 22) skewX(-39.8)">
        <path d="M6-9.8h9v-1.7l5 2.5-5 2.5v-1.7H6z" />
        <path d="M26-9.8h9v-1.7l5 2.5-5 2.5v-1.7h-9z" />
        <path d="M20-3.8h-9v-1.7L6-3l5 2.5v-1.7h9z" />
        <path d="M40-3.8h-9v-1.7L26-3l5 2.5v-1.7h9z" />
      </g>
    </>
  ),
  pc: (accent) => (
    <>
      <rect x="12" y="3" width="40" height="29" rx="3" fill={FACE} />
      <rect x="16" y="7" width="32" height="21" rx="1.5" fill={accent ?? SCREEN} />
      <path d="M27 32h10l2 6H25z" fill={SIDE} />
      <rect x="13" y="38" width="38" height="7" rx="2" fill={TOP} />
      <path d="M17 41.5h30" stroke={MARK} strokeWidth="1.4" strokeLinecap="round" strokeDasharray="1.5 3" />
    </>
  ),
  cloud: () => (
    <>
      <path d="M16 40a10 10 0 0 1-1.6-19.9A13 13 0 0 1 39 13.2 10 10 0 0 1 52.6 22 9 9 0 0 1 50 40z" fill={FACE} />
      <path d="M16 40a10 10 0 0 1-1.6-19.9A13 13 0 0 1 39 13.2 10 10 0 0 1 52.6 22" fill="none" stroke={TOP} strokeWidth="2.5" strokeLinecap="round" />
      <path d="M20 31h24m-4-4 4 4-4 4" fill="none" stroke={MARK} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
  controller: () => (
    <>
      <path d="M16 8l6-6h28l-6 6z" fill={TOP} />
      <path d="M44 8l6-6v38l-6 6z" fill={SIDE} />
      <path d="M16 8h28v38H16z" fill={FACE} />
      <path d="M21 16h18M21 23h18M21 30h18" stroke={MARK} strokeWidth="1.8" strokeLinecap="round" />
      <circle cx="23" cy="39" r="2" fill="#f5b942" />
    </>
  ),
}

// Hình thiết bị trên sơ đồ theo loại
export default function DeviceIcon({ kind, accent, size = 56 }) {
  const draw = SHAPES[kind] ?? SHAPES.pc
  return (
    <svg className="device-icon" width={size} height={size * 0.75} viewBox="0 0 64 48" aria-hidden="true">
      {draw(accent)}
    </svg>
  )
}
