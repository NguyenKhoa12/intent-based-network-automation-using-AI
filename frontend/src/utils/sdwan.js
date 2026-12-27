export const WAN_LABELS = { mpls: 'MPLS', internet: 'Internet', lte: 'LTE/4G' }
export const APP_LABELS = {
  voip: 'Thoại (VoIP)',
  video: 'Họp video',
  erp: 'ERP / nghiệp vụ',
  web: 'Web',
  backup: 'Sao lưu dữ liệu',
  all: 'Mọi lưu lượng',
}
export const PEER_SCOPES = { branches: 'Các chi nhánh khác', all: 'Mọi site khác' }

// Đường đi dạng chữ ("mpls", nhóm chia tải "mpls+internet") -> "MPLS", "MPLS + Internet"
export const pathLabel = (w) => (w ? String(w).split('+').map((x) => WAN_LABELS[x] ?? x).join(' + ') : '—')
// Tên đường liên kết của backend ("CN2" = chi nhánh với trụ sở, "CN2~CN3" = hai chi nhánh) -> "CN2 ↔ CN3"
export const linkLabel = (link, hub) => (String(link).includes('~') ? String(link).replace('~', ' ↔ ') : hub ? `${link} ↔ ${hub}` : String(link))

export const emptySdwan = { app: 'voip', site: '', peer: '', mode: 'single', preferred: 'mpls', balance: [], fallback: '', latency: '', jitter: '', loss: '' }

// Nối danh sách bằng dấu phẩy và chữ và
const and = (xs) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} và ${xs[xs.length - 1]}`)

// Nhóm đường chia tải của biểu mẫu (đường ưu tiên trước)
export const groupOf = (f) => [f.preferred, ...(f.balance ?? []).filter((w) => w !== f.preferred)]

// Chuỗi phạm vi của chính sách SD-WAN
function scopeText(f) {
  if (f.peer === 'branches') return f.site ? `giữa ${f.site} và các chi nhánh khác` : 'giữa các chi nhánh'
  if (f.peer === 'all') return f.site ? `giữa ${f.site} và mọi site khác` : 'giữa mọi site'
  if (f.peer) return f.site ? `giữa ${f.site} và ${f.peer}` : `giữa ${f.peer} và mọi chi nhánh`
  return f.site ? `tại ${f.site}` : 'tại mọi chi nhánh'
}

// Câu intent SD-WAN từ form
export function sdwanSentence(f) {
  const how = f.mode === 'balance' ? `chia tải ${and(groupOf(f).map((w) => WAN_LABELS[w]))}` : `đi ${WAN_LABELS[f.preferred]}`
  let s = `${APP_LABELS[f.app]} ${scopeText(f)} ${how}`
  if (f.fallback) s += `, dự phòng ${WAN_LABELS[f.fallback]}`
  if (f.latency !== '') s += `, trễ ${f.latency} ms`
  if (f.jitter !== '') s += `, jitter ${f.jitter} ms`
  if (f.loss !== '') s += `, mất gói ${f.loss}%`
  return s
}
