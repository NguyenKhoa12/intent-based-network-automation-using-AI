// Số -> chuỗi ms
export const ms = (v) => (v == null ? '—' : `${Math.round(v * 10) / 10} ms`)
// Giây -> mili giây
export const sec = (t) => (t ? t * 1000 : null)
// Điểm MOS thoại (1–4,5) kèm mức: từ 4 tốt, từ 3,6 chấp nhận được, dưới nữa kém
export const mosText = (v) => (v == null ? '—' : `${v.toLocaleString('vi-VN', { maximumFractionDigits: 2 })} (${v >= 4 ? 'tốt' : v >= 3.6 ? 'được' : 'kém'})`)

// Trạng thái một đường WAN: liên kết bị tắt / mất kết nối khi đo / hoạt động / chưa đo
export function linkStatus(l, hub) {
  if (l.link_up === false) return { dot: 'dot-down', text: 'Liên kết đang tắt' }
  if (hub) return { dot: 'dot-up', text: 'Liên kết đang bật' }
  if (!l.last) return { dot: '', text: 'Chưa đo' }
  if (!l.last.up) return { dot: 'dot-down', text: 'Mất kết nối' }
  return { dot: 'dot-up', text: 'Hoạt động' }
}

// Thông số netem đang đặt trên đường (trễ một chiều mỗi đoạn, jitter, mất gói, băng thông)
export function shapingText(sh) {
  if (!sh || !Object.keys(sh).length) return '—'
  const parts = []
  if (sh.delay) parts.push(`trễ ${sh.delay}`)
  if (sh.jitter) parts.push(`jitter ${sh.jitter}`)
  if (sh.loss) parts.push(`mất ${sh.loss}%`)
  if (sh.bw) parts.push(`${sh.bw} Mbps`)
  return parts.join(', ')
}
