import { useEffect, useState } from 'react'
import { getUnregistered } from '../../../api/nms'

const EVERY = 30000

// Thiết bị nối vào controller mà chưa khai báo trong sơ đồ mạng, đọc lại mỗi 30 giây
export function useUnregistered(network) {
  const [got, setGot] = useState(null)
  useEffect(() => {
    if (!network) return undefined
    let alive = true
    const load = () =>
      getUnregistered(network)
        .then((d) => alive && setGot({ network, items: d.items ?? [] }))
        .catch(() => {})
    load()
    const timer = setInterval(load, EVERY)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [network])
  return got && got.network === network ? got.items : []
}
