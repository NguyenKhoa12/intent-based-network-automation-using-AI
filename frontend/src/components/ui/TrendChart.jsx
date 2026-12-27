import { useEffect, useRef, useState } from 'react'

// Biểu đồ đường một chuỗi theo thời gian (SVG, không dùng thư viện): đường 2px, nền mờ dưới đường, lưới mảnh
export default function TrendChart({ points, from, to, yMin = 0, yMax, ticks, height = 180, compact = false, fmt = String, unit = '', label, band }) {
  const wrap = useRef(null)
  const [width, setWidth] = useState(0)
  const [hover, setHover] = useState(null)

  useEffect(() => {
    const el = wrap.current
    if (!el) return undefined
    const ro = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const data = points.filter((p) => p.t != null && (from == null || p.t >= from) && (to == null || p.t <= to))
  const vals = data.map((p) => p.v).filter((v) => v != null)
  const top = yMax ?? Math.max(...vals, band ? band[1] : 0, 0) * 1.15
  const hi = top > yMin ? top : yMin + 1
  const t0 = from ?? data[0]?.t ?? 0
  const t1 = Math.max(to ?? data[data.length - 1]?.t ?? 1, t0 + 1)
  const padL = compact ? 2 : 34
  const padR = compact ? 6 : 10
  const padT = compact ? 6 : 10
  const padB = compact ? 4 : 22
  const w = Math.max(width - padL - padR, 1)
  const h = height - padT - padB
  const x = (t) => padL + ((t - t0) / (t1 - t0)) * w
  const y = (v) => padT + h - ((Math.min(Math.max(v, yMin), hi) - yMin) / (hi - yMin)) * h

  const segs = []
  let cur = []
  for (const p of data) {
    if (p.v == null) {
      if (cur.length) segs.push(cur)
      cur = []
    } else cur.push(p)
  }
  if (cur.length) segs.push(cur)
  const line = segs.map((s) => s.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join('')).join('')
  const area = compact ? '' : segs.map((s) => `M${x(s[0].t).toFixed(1)},${y(yMin)}` + s.map((p) => `L${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join('') + `L${x(s[s.length - 1].t).toFixed(1)},${y(yMin)}Z`).join('')
  const last = [...data].reverse().find((p) => p.v != null)

  const nearest = (px) => {
    let best = null
    let dist = Infinity
    data.forEach((p, i) => {
      const d = Math.abs(x(p.t) - px)
      if (d < dist) {
        dist = d
        best = i
      }
    })
    return best
  }
  const onMove = (e) => {
    const r = wrap.current.getBoundingClientRect()
    setHover(nearest(e.clientX - r.left))
  }
  const onKey = (e) => {
    if (!data.length) return
    if (e.key === 'ArrowLeft') setHover((i) => Math.max(0, (i ?? data.length) - 1))
    else if (e.key === 'ArrowRight') setHover((i) => Math.min(data.length - 1, (i ?? -1) + 1))
    else if (e.key === 'Escape') setHover(null)
  }
  const hp = hover != null ? data[hover] : null
  const clock = (t) => new Date(t).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', second: compact ? undefined : '2-digit' })
  const axisTimes = compact ? [] : [t0, (t0 + t1) / 2, t1]
  const summary = label ? `${label}: ${vals.length} điểm đo${last ? `, gần nhất ${fmt(last.v)} ${unit}` : ''}` : undefined

  return (
    <div
      ref={wrap}
      className={'trend' + (compact ? ' trend-compact' : '')}
      style={{ height }}
      onPointerMove={onMove}
      onPointerLeave={() => setHover(null)}
      onKeyDown={onKey}
      onBlur={() => setHover(null)}
      tabIndex={0}
      role="img"
      aria-label={summary}
    >
      {width > 0 && (
        <svg width={width} height={height} aria-hidden="true">
          {!compact && (ticks ?? []).map((tk) => (
            <g key={tk.v}>
              <line className="trend-grid" x1={padL} x2={padL + w} y1={y(tk.v)} y2={y(tk.v)} />
              <text className="trend-axis" x={padL - 6} y={y(tk.v) + 3.5} textAnchor="end">{tk.label ?? tk.v}</text>
            </g>
          ))}
          {axisTimes.map((t, i) => (
            <text key={i} className="trend-axis" x={x(t)} y={height - 6} textAnchor={i === 0 ? 'start' : i === 2 ? 'end' : 'middle'}>{clock(t)}</text>
          ))}
          {band && (
            <rect className="trend-band" x={padL} width={w} y={y(band[1])} height={Math.max(y(band[0]) - y(band[1]), 1)}>
              <title>Dải bình thường đã học: {fmt(band[0])}–{fmt(band[1])} {unit}</title>
            </rect>
          )}
          {area && <path className="trend-area" d={area} />}
          <path className="trend-line" d={line} />
          {hp && <line className="trend-cross" x1={x(hp.t)} x2={x(hp.t)} y1={padT} y2={padT + h} />}
          {last && !hp && <circle className="trend-dot" cx={x(last.t)} cy={y(last.v)} r={compact ? 3 : 4} />}
          {hp && hp.v != null && <circle className="trend-dot" cx={x(hp.t)} cy={y(hp.v)} r={4} />}
        </svg>
      )}
      {hp && (
        <div className="trend-tip" style={{ left: Math.min(Math.max(x(hp.t), 60), Math.max(width - 60, 60)) }}>
          <b>{hp.v == null ? 'Không đo được' : `${fmt(hp.v)}${unit ? ' ' + unit : ''}`}</b>
          <span>{clock(hp.t)}</span>
        </div>
      )}
    </div>
  )
}
