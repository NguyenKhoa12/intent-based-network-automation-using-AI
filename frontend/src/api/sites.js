import { useSyncExternalStore } from 'react'
import { put, request } from './http'

// Danh sách chi nhánh được xem
export const listSites = () => request('/api/sites')
// Một chi nhánh
export const getSite = (code) => request(`/api/sites/${encodeURIComponent(code)}`)
// Sửa hồ sơ (tên, thành phố, quốc gia, địa chỉ, người phụ trách, điện thoại, email, ghi chú); chuỗi rỗng = về mặc định
export const updateSite = (code, body) => put(`/api/sites/${encodeURIComponent(code)}`, body)
// Đổi tên doanh nghiệp
export const updateEnterprise = (name) => put('/api/sites/enterprise', { name })

const INTERVAL = 10000
let data = null
let timer = null
const listeners = new Set()

// Tải danh sách chi nhánh và báo cho các trang đang xem
async function tick() {
  try {
    data = await listSites()
  } catch (e) {
    data = data ?? { error: e.message, sites: [], node_sites: {}, countries: [] }
  }
  listeners.forEach((l) => l())
}

// Tải lại ngay (sau khi sửa hồ sơ, đổi tài khoản...)
export const refreshSites = () => tick()

// Đăng ký nghe danh sách chi nhánh, tự làm mới định kỳ
function subscribe(listener) {
  listeners.add(listener)
  if (listeners.size === 1) {
    tick()
    timer = setInterval(tick, INTERVAL)
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      clearInterval(timer)
      timer = null
    }
  }
}

// Danh sách chi nhánh dùng chung, tự làm mới
export function useSites() {
  return useSyncExternalStore(subscribe, () => data)
}
