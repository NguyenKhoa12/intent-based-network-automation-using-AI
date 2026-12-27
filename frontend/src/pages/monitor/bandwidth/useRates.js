import { useEffect, useState } from 'react'
import { getQueues } from '../../../api/nms'

export const LIVE_MS = 5 * 60 * 1000

// Máy -> { up, down } (Mbps máy gửi, máy nhận) đọc ở cổng switch nối với máy
export function hostRates(live) {
  const isHost = new Set((live?.nodes ?? []).filter((n) => n.type === 'host').map((n) => n.id))
  const out = {}
  for (const l of live?.links ?? []) {
    const h = isHost.has(l.source) ? l.source : isHost.has(l.target) ? l.target : null
    if (h && l.rx_mbps != null) out[h] = { up: l.rx_mbps, down: l.tx_mbps }
  }
  return out
}

// Giữ tốc độ trực tiếp của mọi máy trong 5 phút gần nhất, tính từ lúc mở trang
export function useRateHistory(live) {
  const [seen, setSeen] = useState({ at: 0, rows: [] })
  const at = (live?.updated_at ?? 0) * 1000
  if (at > seen.at) setSeen({ at, rows: [...seen.rows.filter((r) => r.t > at - LIVE_MS), { t: at, rates: hostRates(live) }] })
  return seen.rows
}

// Hỏi hàng đợi mỗi 5 giây; giữ lần đọc trước để tính tốc độ và lần đọc đầu để tính số gói bị bỏ thêm
export function useQueues(network, enabled) {
  const [s, setS] = useState({ first: null, prev: null, now: null, error: '' })
  useEffect(() => {
    if (!enabled) return undefined
    let alive = true
    const load = () => getQueues(network).then(
      (d) => alive && setS((o) => ({ first: o.first ?? d, prev: o.now, now: d, error: '' })),
      (e) => alive && setS((o) => ({ ...o, error: e.message })),
    )
    load()
    const t = setInterval(load, 5000)
    return () => { alive = false; clearInterval(t) }
  }, [network, enabled])
  return s
}
