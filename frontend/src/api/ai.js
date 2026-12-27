import { post, put, request } from './http'

// Chuỗi query từ các tham số khác rỗng
const q = (params) => {
  const p = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v != null))
  return p.toString() ? `?${p}` : ''
}

// Cài đặt + tình trạng các chức năng AI
export const getAiFeatures = () => request('/api/ai/features')
// Lưu cài đặt chức năng AI
export const saveAiFeatures = (changes) => put('/api/ai/features', changes)

// SL06 phản hồi bộ hiểu câu (câu gõ -> intent cuối cùng)
export const getFeedback = (status) => request('/api/ai/feedback' + q({ status }))
// Đổi trạng thái phản hồi bộ hiểu câu
export const setFeedbackStatus = (id, status) => put(`/api/ai/feedback/${id}`, { status })
// Đưa phản hồi vào tập kiểm tra
export const feedbackToTestset = (id) => post(`/api/ai/feedback/${id}/testset`)

// BL05 cảnh báo backend + sự cố đã gom
export const getIncidents = (network, hours = 168) => request('/api/ai/alerts' + q({ network, hours, view: 'incidents' }))

// Quét flow lạ trên mạng
export const scanUnmanaged = () => post('/api/ai/unmanaged/scan')

export const RISK = {
  low: { label: 'Rủi ro thấp', badge: 'badge-success' },
  medium: { label: 'Rủi ro trung bình', badge: 'badge-warning' },
  high: { label: 'Rủi ro cao', badge: 'badge-danger' },
}
// Tỉ lệ -> phần trăm, không có thì —
export const pct = (v) => (v == null ? '—' : `${Math.round(v * 100)}%`)
