import { useSyncExternalStore } from 'react'

const KEY = 'topo-flow-on'
const LEVELS = [10, 1]
const BIAS = 1.5
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)')
const listeners = new Set()

// Báo cho component biết công tắc hoặc chế độ giảm chuyển động vừa đổi
function subscribe(fn) {
  listeners.add(fn)
  REDUCED.addEventListener('change', fn)
  return () => {
    listeners.delete(fn)
    REDUCED.removeEventListener('change', fn)
  }
}

// Bật / tắt hiệu ứng lưu lượng, nhớ trên máy này
export function setFlowOn(on) {
  localStorage.setItem(KEY, on ? '1' : '0')
  listeners.forEach((fn) => fn())
}

// Trạng thái hiệu ứng: { on: có chạy không, reduced: máy đang đặt giảm chuyển động }
export function useFlowEffect() {
  const state = useSyncExternalStore(subscribe, () => (REDUCED.matches ? 'reduced' : localStorage.getItem(KEY) === '0' ? 'off' : 'on'))
  return { on: state === 'on', reduced: state === 'reduced' }
}

// Mức tốc độ nét chạy theo Mbps: 1 chậm (dưới 1), 2 vừa (1 đến 10), 3 nhanh (từ 10)
const levelOf = (mbps) => (mbps >= LEVELS[0] ? 3 : mbps >= LEVELS[1] ? 2 : 1)

// Dữ liệu đi ngược chiều vẽ dây nhiều hơn hẳn (rx / tx đo ở cổng switch của dây)
function isBack(l) {
  if (typeof l.rx_mbps !== 'number' || typeof l.tx_mbps !== 'number' || !(l.iface || l.node_iface)) return false
  const fromSwitch = l.iface ? l.iface.replace(/-eth.*$/, '') === l.source : l.node_iface.replace(/-.*$/, '') !== l.source
  const [ahead, back] = fromSwitch ? [l.tx_mbps, l.rx_mbps] : [l.rx_mbps, l.tx_mbps]
  return back > ahead * BIAS
}

// Thuộc tính đường nối khi dây có lưu lượng: nét chạy theo mức Mbps và chiều nhiều dữ liệu hơn
export const flowProps = (l) => ({ animated: true, className: `flow-${levelOf(l.mbps)}${isBack(l) ? ' flow-back' : ''}` })
