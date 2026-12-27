import { useCallback, useEffect, useState } from 'react'
import { post, request } from './http'

// Tóm tắt phần tái hiện mạng doanh nghiệp: định tuyến động, máy chủ ứng dụng, nhật ký, IPsec, QoS, quản trị, lớp 2, 802.1X
export const getLabSummary = () => request('/api/lab/summary')
// Phiên BFD / BGP / OSPF và tuyến BIRD của từng router
export const getRouting = () => request('/api/lab/routing')
// Mã hóa overlay: chứng thư, SA, bộ đếm gói từng cặp đường hầm
export const getIpsec = () => request('/api/lab/ipsec')
// Thu hồi chứng thư của một router
export const revokeCert = (router) => post('/api/lab/ipsec/revoke', { router })
// Khôi phục chứng thư đã thu hồi
export const restoreCert = (router) => post('/api/lab/ipsec/restore', { router })
// Đổi khóa ngay mọi đường hầm
export const rekeyIpsec = () => post('/api/lab/ipsec/rekey', {})
// Nhật ký tập trung trên máy chủ Syslog
export function getSyslog({ query, src, minSev, limit = 200 } = {}) {
  const params = new URLSearchParams(Object.entries({ query, src, min_sev: minSev, limit }).filter(([, v]) => v != null && v !== ''))
  return request(`/api/lab/syslog?${params}`)
}
// Bảng gắn kết DHCP Snooping / DAI / IP Source Guard
export const getL2sec = () => request('/api/lab/l2sec')
// Gửi gói giả mạo từ một máy và xem switch có chặn không
export const testL2sec = (host, kind) => post('/api/lab/l2sec/test', { host, kind })
// Mở lại cổng access mà BPDU Guard đã khóa
export const reopenL2Port = (port, host) => post('/api/lab/l2sec/reopen', { port, host })
// Trạng thái 802.1X từng cổng
export const getDot1x = () => request('/api/lab/dot1x')
// Đăng xuất / đăng nhập lại 802.1X trên một máy
export const dot1xAction = (host, action) => post('/api/lab/dot1x/action', { host, action })
// Máy quản trị hỏi SNMPv3 một router
export const pollSnmp = (router, src) => post('/api/lab/snmp', { router, src })
// Thử SSH vào router từ một máy
export const checkSsh = (router, src) => post('/api/lab/ssh', { router, src })
// Hàng đợi ưu tiên theo DSCP trên đường hầm WAN
export const getQos = () => request('/api/lab/qos')

const OLD_BACKEND = 'Máy chủ backend đang chạy mã cũ, chưa có phần này: sudo systemctl restart netlab-backend'

// Hỏi một API xem định kỳ khi enabled; reload() để hỏi ngay sau một thao tác
export function usePoll(fn, enabled, interval = 5000) {
  const [state, setState] = useState({ data: null, error: null })
  const reload = useCallback(
    () =>
      fn()
        .then((data) => setState({ data, error: null }))
        .catch((e) => setState((s) => ({ data: s.data, error: e.status === 404 ? OLD_BACKEND : e.message }))),
    [fn],
  )
  useEffect(() => {
    if (!enabled) return undefined
    reload()
    if (!interval) return undefined
    const t = setInterval(reload, interval)
    return () => clearInterval(t)
  }, [enabled, reload, interval])
  return [state, reload]
}
