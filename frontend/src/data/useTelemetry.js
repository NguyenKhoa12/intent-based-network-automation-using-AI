import { useEffect, useState } from 'react'
import { getSwitchStats, getTelemetry } from '../api/nms'

const EVERY = 30000
const OLD_BACKEND = 'Máy chủ backend đang chạy mã cũ, chưa có phần này: sudo systemctl restart netlab-backend'

// Hỏi lại một hàm đọc dữ liệu theo mạng mỗi 30 giây: { data, error } của đúng mạng đang xem
function usePolled(network, load) {
  const [got, setGot] = useState(null)
  useEffect(() => {
    if (!network) return undefined
    let alive = true
    const run = () =>
      load(network)
        .then((d) => alive && setGot({ network, data: d, error: null }))
        .catch((e) => alive && setGot((g) => ({ network, data: g?.network === network ? g.data : null, error: e.status === 404 ? OLD_BACKEND : e.message })))
    run()
    const timer = setInterval(run, EVERY)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [network, load])
  return got && got.network === network ? got : { data: null, error: null }
}

// Số bản ghi telemetry đã thu của mạng (đo SLA WAN, lưu lượng, sức khỏe), đọc lại mỗi 30 giây
export const useTelemetry = (network) => usePolled(network, getTelemetry)

// Số flow, byte nhận / gửi, cổng đang lên của từng switch đang chạy, đọc lại mỗi 30 giây
export const useSwitchStats = (network) => usePolled(network, getSwitchStats)
