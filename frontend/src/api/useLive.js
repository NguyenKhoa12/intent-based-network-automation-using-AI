import { useSyncExternalStore } from 'react'
import { getLive } from './networks'

const INTERVAL = 2000

let live = null
let timer = null
const listeners = new Set()

// Tải trạng thái mạng đang chạy và báo cho các trang đang xem
async function tick() {
  try {
    live = await getLive()
  } catch {
    live = live ?? { running: false }
  }
  listeners.forEach((l) => l())
}

// Đăng ký nghe trạng thái mạng, tự làm mới định kỳ
function subscribe(listener) {
  listeners.add(listener)
  if (listeners.size === 1) {
    tick()
    timer = setInterval(tick, INTERVAL)
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      clearInterval(timer)
      timer = null
    }
  }
}

// Trạng thái mạng đang chạy dùng chung
export function useLive() {
  return useSyncExternalStore(subscribe, () => live)
}

// Tra cứu nhanh trên dữ liệu live
export const liveNodes = (lv, type) => (lv?.running ? lv.nodes.filter((n) => !type || n.type === type) : [])
// Liên kết dữ liệu của mạng đang chạy (bỏ liên kết controller)
export const liveDataLinks = (lv) => (lv?.running ? lv.links.filter((l) => l.kind !== 'control') : [])

// host -> { switch, port }: cổng phía switch nối tới host (cổng access khi gán VLAN)
export function liveHostPorts(lv) {
  if (!lv?.running) return {}
  const types = Object.fromEntries(lv.nodes.map((n) => [n.id, n.type]))
  const out = {}
  for (const l of liveDataLinks(lv)) {
    const [host, sw] = types[l.source] === 'host' ? [l.source, l.target] : [l.target, l.source]
    if (types[host] === 'host' && types[sw] === 'switch' && l.iface && !out[host]) out[host] = { switch: sw, port: l.iface }
  }
  return out
}

// Liên kết giữa hai switch: cổng trunk (mang mọi VLAN)
export const liveTrunks = (lv) => {
  if (!lv?.running) return []
  const sw = new Set(lv.nodes.filter((n) => n.type === 'switch').map((n) => n.id))
  return liveDataLinks(lv).filter((l) => sw.has(l.source) && sw.has(l.target))
}
