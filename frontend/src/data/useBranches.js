import { useCallback, useEffect, useState } from 'react'
import { getBranches } from '../api/nms'

const EVERY = 15000

export const BRANCH_STATUS = {
  pending: ['badge-warning', 'Chờ duyệt'],
  failed: ['badge-danger', 'Dựng lỗi'],
  active: ['badge-success', 'Đang hoạt động'],
  rejected: ['', 'Bị từ chối'],
  removed: ['', 'Đã đóng'],
}

// Yêu cầu mở / đóng chi nhánh của một mạng, đọc lại mỗi 15 giây
export function useBranches(network) {
  const [got, setGot] = useState(null)
  const [error, setError] = useState('')
  const reload = useCallback(
    () =>
      network
        ? getBranches(network).then(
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
