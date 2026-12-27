import { fmtTime } from './format'

// Chu kỳ lấy mẫu (giây) -> "5 giây" / "2 phút"
const every = (s) => (s >= 60 ? `${Math.round(s / 60)} phút` : `${s} giây`)

// Chú thích từng nguồn telemetry: số bản ghi, chu kỳ lấy mẫu, thời gian giữ, lần cuối
export function telemetryDetail(t) {
  return (t?.sources ?? [])
    .map((x) => `${x.label}: ${x.count.toLocaleString('vi-VN')} bản ghi · mỗi ${every(x.interval)} · giữ ${Math.round(x.keep_hours)} giờ · ${x.live ? 'đang thu' : 'tạm dừng'}${x.last ? ` (lần cuối ${fmtTime(x.last * 1000)})` : ''}`)
    .join('\n')
}
