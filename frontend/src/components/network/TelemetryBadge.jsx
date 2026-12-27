import { telemetryDetail } from '../../utils/telemetry'

// Huy hiệu "Telemetry: đang thu (N bản ghi)" như thanh trên của NMS
export default function TelemetryBadge({ data, error }) {
  if (!data) return error ? <span className="badge" title={error}>Telemetry: chưa đọc được</span> : null
  return (
    <span className={'badge ' + (data.live ? 'badge-success' : 'badge-warning')} title={telemetryDetail(data)}>
      <span className={'dot ' + (data.live ? 'dot-up' : 'dot-warn')} />
      Telemetry: {data.live ? 'đang thu' : 'tạm dừng'} ({data.total.toLocaleString('vi-VN')} bản ghi)
    </span>
  )
}
