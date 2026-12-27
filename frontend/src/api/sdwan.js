import { useCallback, useEffect, useState } from 'react'
import { post, request } from './http'

// Tổng quan SD-WAN
export const getSdwan = () => request('/api/sdwan')
// Đo SLA ngay (rồi đánh giá chọn đường như vòng tự động): { results, duration_ms, evaluate }
export const measureWan = () => post('/api/sdwan/measure', {})
// Lịch sử chuyển đường SD-WAN
export const listWanEvents = (limit = 500) => request(`/api/sdwan/events?limit=${limit}`)
// Ra Internet trực tiếp (DIA) tại từng site — đường ra và ping thật qua NAT tới máy chủ công cộng mô phỏng (chỉ đọc)
export const checkDia = () => request('/api/sdwan/dia')
// Giả lập đường kém
export const impairWan = (body) => post('/api/control/wan/impair', body)
// Ngưỡng SLA gợi ý theo số đo thật của các đường WAN cho biểu mẫu chính sách
export function getSlaHint({ network, app, site, peer, preferred, fallback, balance }) {
  const params = new URLSearchParams(Object.entries({ network, app, site, peer, preferred, fallback, balance }).filter(([, v]) => v))
  return request(`/api/sdwan/sla-hint?${params}`)
}

// Hỏi lại định kỳ (vòng SD-WAN của backend đo mỗi vài giây); reload() để hỏi ngay sau một thao tác
export function useSdwan(interval = 5000) {
  const [data, setData] = useState(null)
  const reload = useCallback(
    () =>
      getSdwan()
        .then(setData)
        .catch((e) => setData((d) => ({ ...(d ?? {}), error: e.message }))),
    [],
  )
  useEffect(() => {
    reload()
    const t = setInterval(reload, interval)
    return () => clearInterval(t)
  }, [reload, interval])
  return [data, reload]
}
