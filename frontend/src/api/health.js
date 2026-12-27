import { post, request } from './http'

// Trang Sức khỏe mạng (backend ibn/assurance/health.py)
export const getHealth = (minutes = 60) => request(`/api/health?minutes=${minutes}`)
// Đo ngay (ping thật các cặp host mẫu), lưu vào lịch sử; cần quyền network.control
export const measureHealth = () => post('/api/health/measure')
