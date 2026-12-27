import { useSyncExternalStore } from 'react'
import { getLive } from './networks'

const INTERVAL = 2000
const SILENT = 10000
const OFF = { running: false }

let live = null
let asked = null
let timer = null
const listeners = new Set()

// Đổi trạng thái đang giữ và báo cho các trang đang xem
function publish(next) {
  live = next
  listeners.forEach((l) => l())
}

// Tải trạng thái mạng đang chạy; máy chủ im quá 10 giây thì coi như mạng chưa chạy, không giữ số liệu cũ
async function tick() {
  asked = asked ?? Date.now()
  if (live?.running && Date.now() - asked > SILENT) publish(OFF)
  try {
    const got = await getLive()
    asked = null
    publish(got)
  } catch {
    if (!live) publish(OFF)
  }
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
      asked = null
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
