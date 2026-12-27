import { useCallback, useEffect, useState } from 'react'
import { post, request } from './http'

// Trạng thái mạng đang chạy
export const getControlStatus = () => request('/api/control/status')
// Ping mọi cặp máy
export const runPingAll = () => post('/api/control/pingall')
// Ping giữa hai máy
export const runPing = (src, dst) => post('/api/control/ping', { src, dst })
// Đo băng thông giữa hai máy
export const runIperf = (src, dst) => post('/api/control/iperf', { src, dst })
// Bật / tắt một liên kết
export const setLink = (a, b, up) => post('/api/control/link', { a, b, up })
// Kiểm tra dịch vụ (DNS, DHCP, web, mail, NTP, Syslog, cổng TCP) từ một máy
export const runServiceCheck = (src, kind, name, extra = {}) => post('/api/control/service-check', { src, kind, name, ...extra })
// Mạng chạy ở chế độ OVS + ONOS: switch, liên kết, host, flow ONOS đang giữ (đọc thẳng từ ONOS qua netlab-agent)
export const getSdnView = () => request('/api/control/sdn')

// Trạng thái netlab-agent (mạng đang chạy, đang dựng hay dựng lỗi); refresh() để hỏi lại
export function useControlStatus() {
  const [status, setStatus] = useState(null)
  const refresh = useCallback(
    () =>
      getControlStatus()
        .then(setStatus)
        .catch((e) => setStatus({ available: false, running: false, reason: e.message })),
    [],
  )
  useEffect(() => {
    refresh()
  }, [refresh])
  return [status, refresh]
}
