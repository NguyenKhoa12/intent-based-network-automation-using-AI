import { useCallback, useEffect, useState } from 'react'
import { getOnboarding } from '../api/nms'

const EVERY = 15000

export const ONBOARD_STATUS = {
  pending: ['badge-warning', 'Chờ duyệt'],
  planned: ['badge-primary', 'Khai báo trước · chờ kết nối'],
  rejected: ['badge-danger', 'Đã từ chối · đang cách ly'],
  active: ['badge-success', 'Đang hoạt động'],
  removed: ['', 'Đã rút khỏi mạng'],
}

// Danh sách tiếp nhận thiết bị của một mạng, đọc lại mỗi 15 giây; reload(true) nhờ hệ thống dò lại ngay
export function useOnboarding(network) {
  const [got, setGot] = useState(null)
  const [error, setError] = useState('')
  const reload = useCallback(
    (fresh = false) =>
      network
        ? getOnboarding(network, fresh).then(
            (d) => {
              setGot({ network, data: d })
              setError('')
            },
            (e) => setError(e.message),
          )
        : Promise.resolve(),
    [network],
  )
  useEffect(() => {
    if (!network) return undefined
    reload()
    const timer = setInterval(() => reload(), EVERY)
    return () => clearInterval(timer)
  }, [network, reload])
  return { data: got && got.network === network ? got.data : null, error, reload }
}
