import { put, request } from './http'

// Danh sách mạng
export const listNetworks = () => request('/api/networks')

// Sơ đồ của một mạng
export const getTopology = (id) => request(`/api/networks/${encodeURIComponent(id)}/topology`)

// Mạng Mininet đang chạy thật (do runner.py trong máy ảo ghi ra).
export const getLive = () => request('/api/live')

// Bố cục sơ đồ do người dùng sắp xếp (nút "Sửa sơ đồ"), mỗi mạng một bố cục dùng chung
export const getLayout = (id) => request(`/api/networks/${encodeURIComponent(id)}/layout`)
// Lưu bố cục (rỗng = về xếp tự động); cần quyền sửa cấu hình
export const saveLayout = (id, layout) => put(`/api/networks/${encodeURIComponent(id)}/layout`, layout)
