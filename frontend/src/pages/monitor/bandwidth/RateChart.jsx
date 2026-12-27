import { useEffect, useRef, useState } from 'react'
import { fmtNum } from '../../../utils/format'

const SERIES = [['up', 'Máy gửi'], ['down', 'Máy nhận']]
const PAD = { l: 44, r: 12, t: 12, b: 24 }

// Các vạch chia đẹp từ 0 tới mức cao nhất (bước 1, 2, 5 × 10ⁿ)
function niceTicks(top) {
  const raw = top / 4
  const p = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10].map((k) => k * p).find((s) => s >= raw)
  return Array.from({ length: Math.ceil(top / step - 1e-9) + 1 }, (_, i) => i * step)
}

// Biểu đồ tốc độ gửi / nhận của một máy theo thời gian, kèm vạch mức trần của intent
export default function RateChart({ points, from, to, limit, label, height = 240 }) {
  const wrap = useRef(null)
  const [width, setWidth] = useState(0)
  const [hover, setHover] = useState(null)

  useEffect(() => {
    const el = wrap.current
    const ro = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const ticks = niceTicks(Math.max(1, (limit ?? 0) * 1.15, ...points.flatMap((p) => [p.up, p.down])))
  const top = ticks[ticks.length - 1]
  const w = Math.max(width - PAD.l - PAD.r, 1)
  const h = height - PAD.t - PAD.b
  const x = (t) => PAD.l + ((t - from) / Math.max(to - from, 1)) * w
  const y = (v) => PAD.t + h - (Math.min(v, top) / top) * h
  const path = (k) => points.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p[k]).toFixed(1)}`).join('')
  const clock = (t) => new Date(t).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', second: to - from <= 3600000 ? '2-digit' : undefined })
  const at = hover != null ? points[Math.min(hover, points.length - 1)] : null
  const end = points[points.length - 1]

  const onMove = (e) => {
    const px = e.clientX - wrap.current.getBoundingClientRect().left
    let best = 0
    points.forEach((p, i) => { if (Math.abs(x(p.t) - px) < Math.abs(x(points[best].t) - px)) best = i })
    setHover(points.length ? best : null)
  }
  const onKey = (e) => {
    if (e.key === 'ArrowLeft') setHover((i) => Math.max(0, (i ?? points.length) - 1))
    else if (e.key === 'ArrowRight') setHover((i) => Math.min(points.length - 1, (i ?? -1) + 1))
    else if (e.key === 'Escape') setHover(null)
  }

  return (
    <div ref={wrap} className="trend" style={{ height }} tabIndex={0} role="img" onPointerMove={onMove} onPointerLeave={() => setHover(null)} onKeyDown={onKey} onBlur={() => setHover(null)}
      aria-label={`${label}: ${points.length} điểm đo${end ? `, gần nhất gửi ${fmtNum(end.up)} Mbps, nhận ${fmtNum(end.down)} Mbps` : ''}${limit ? `, mức trần ${limit} Mbps` : ''}`}>
      {width > 0 && (
        <svg width={width} height={height} aria-hidden="true">
          {ticks.map((v) => (
            <g key={v}>
              <line className="trend-grid" x1={PAD.l} x2={PAD.l + w} y1={y(v)} y2={y(v)} />
              <text className="trend-axis" x={PAD.l - 6} y={y(v) + 3.5} textAnchor="end">{fmtNum(v)}</text>
            </g>
          ))}
          {[from, (from + to) / 2, to].map((t, i) => (
            <text key={i} className="trend-axis" x={x(t)} y={height - 6} textAnchor={['start', 'middle', 'end'][i]}>{clock(t)}</text>
          ))}
          {limit != null && (
            <>
              <line className="rate-limit" x1={PAD.l} x2={PAD.l + w} y1={y(limit)} y2={y(limit)} />
              <text className="trend-axis rate-limit-label" x={PAD.l + 6} y={y(limit) - 6}>Mức trần {fmtNum(limit)} Mbps</text>
            </>
          )}
          {SERIES.map(([k]) => <path key={k} className={`rate-line rate-${k}`} d={path(k)} />)}
          {at && <line className="trend-cross" x1={x(at.t)} x2={x(at.t)} y1={PAD.t} y2={PAD.t + h} />}
          {(at ?? end) && SERIES.map(([k]) => <circle key={k} className={`rate-dot rate-${k}`} cx={x((at ?? end).t)} cy={y((at ?? end)[k])} r={4} />)}
        </svg>
      )}
      {at && (
        <div className="trend-tip rate-tip" style={{ left: Math.min(Math.max(x(at.t), 80), Math.max(width - 80, 80)) }}>
          <span>{clock(at.t)}</span>
          {SERIES.map(([k, name]) => <div key={k}><i className={`rate-key rate-${k}`} /><b>{fmtNum(at[k])} Mbps</b><span>{name}</span></div>)}
          {limit != null && <div><i className="rate-key rate-key-limit" /><b>{fmtNum(limit)} Mbps</b><span>Mức trần</span></div>}
        </div>
      )}
    </div>
  )
}

// Chú thích hai đường của biểu đồ kèm giá trị gần nhất
export function RateLegend({ end, limit }) {
  return (
    <div className="rate-legend">
      {SERIES.map(([k, name]) => <span key={k}><i className={`rate-key rate-${k}`} />{name}{end && <b>{fmtNum(end[k])} Mbps</b>}</span>)}
      {limit != null && <span><i className="rate-key rate-key-limit" />Mức trần<b>{fmtNum(limit)} Mbps mỗi chiều</b></span>}
    </div>
  )
}
