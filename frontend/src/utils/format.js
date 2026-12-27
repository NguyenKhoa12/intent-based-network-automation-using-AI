// Tên mạng đặt trong câu (start: đứng đầu câu), không lặp chữ khi tên doanh nghiệp đã bắt đầu bằng "Mạng"
export function networkTitle(name, start = true) {
  if (/^mạng/i.test(name ?? '')) return name
  return `${start ? 'Mạng' : 'mạng'} ${name ?? ''}`
}

// Thời điểm -> chuỗi ngày giờ
export const fmtTime = (ts) => (ts ? new Date(ts).toLocaleString('vi-VN') : '—')
// Thời điểm -> giờ:phút
export const fmtClock = (ts) => (ts ? new Date(ts).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' }) : '')

// Thời điểm -> bao lâu trước
export function fmtAgo(ts) {
  const s = Math.round((Date.now() - ts) / 1000)
  if (s < 60) return 'vừa xong'
  if (s < 3600) return `${Math.floor(s / 60)} phút trước`
  if (s < 86400) return `${Math.floor(s / 3600)} giờ trước`
  return `${Math.floor(s / 86400)} ngày trước`
}

// Khoảng thời gian (ms) -> "45 giây", "3 phút 12 giây", "2 giờ 5 phút"
export function fmtDuration(ms) {
  const s = Math.max(0, Math.round(ms / 1000))
  if (s < 60) return `${s} giây`
  if (s < 3600) return `${Math.floor(s / 60)} phút` + (s % 60 ? ` ${s % 60} giây` : '')
  const m = Math.floor((s % 3600) / 60)
  return `${Math.floor(s / 3600)} giờ` + (m ? ` ${m} phút` : '')
}


// Tải một file chữ (YAML, JSON...) về máy
export function downloadText(filename, content, type = 'text/plain') {
  const url = URL.createObjectURL(new Blob([content], { type: `${type};charset=utf-8` }))
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

// Tải file CSV (mở được bằng Excel, có BOM để hiện đúng tiếng Việt)
export function downloadCsv(filename, header, rows) {
  const esc = (v) => {
    const s = v == null ? '' : String(v)
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  const csv = [header, ...rows].map((r) => r.map(esc).join(',')).join('\r\n')
  const url = URL.createObjectURL(new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

// Số đo kiểu Việt Nam (dấu phẩy thập phân): số nhỏ giữ nhiều chữ số lẻ hơn (0,003 % lỗi cổng, 0,12 ms trễ trong LAN)
export function fmtNum(v) {
  if (v == null) return '—'
  const a = Math.abs(v)
  const digits = a === 0 || a >= 100 ? 0 : a < 0.1 ? 3 : a < 10 ? 2 : 1
  return Number(v).toLocaleString('vi-VN', { maximumFractionDigits: digits })
}

// Số byte -> chuỗi gọn (B, KB, MB, GB)
export function fmtBytes(v) {
  if (v == null) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let n = Number(v)
  let i = 0
  while (Math.abs(n) >= 1024 && i < units.length - 1) {
    n /= 1024
    i += 1
  }
  return `${n.toLocaleString('vi-VN', { maximumFractionDigits: i === 0 ? 0 : 1 })} ${units[i]}`
}
