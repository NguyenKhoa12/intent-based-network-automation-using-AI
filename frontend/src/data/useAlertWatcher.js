import { useEffect, useRef } from 'react'
import { alertSummary } from '../api/nms'
import { toast } from '../components/ui/toast'
import { setState } from './store'

const POLL = 10000

// Rút gọn lý do dài để vừa thông báo nổi
const cut = (s) => (s.length > 140 ? `${s.slice(0, 140)}...` : s)

// Lấy lại số cảnh báo và số yêu cầu chờ duyệt ở thanh trên cùng
export const refreshAlertSummary = () => alertSummary().then((s) => setState((st) => ({ ...st, alertSummary: s })), () => {})

// Theo dõi cảnh báo mới và yêu cầu mới chờ mình duyệt để hiện thông báo
export function useAlertWatcher() {
  const lastId = useRef(null)
  const lastRequest = useRef(null)

  useEffect(() => {
    let alive = true
    const tick = async () => {
      let s
      try {
        s = await alertSummary()
      } catch {
        return
      }
      if (!alive) return
      setState((st) => ({ ...st, alertSummary: s }))
      const last = s.last
      if (last && lastId.current !== null && last.id > lastId.current && last.severity === 'critical') {
        toast(`Cảnh báo mức Cao: ${last.message}`, 'error')
      }
      if (last) lastId.current = Math.max(lastId.current ?? 0, last.id)
      else if (lastId.current === null) lastId.current = 0
      const request = s.approvals?.last
      if (request && lastRequest.current !== null && request.id > lastRequest.current) {
        toast(`Yêu cầu #${request.id} của ${request.username} đang chờ duyệt: ${request.summary}${request.reason ? `. Lý do: ${cut(request.reason)}` : ''}`)
      }
      lastRequest.current = Math.max(lastRequest.current ?? 0, request?.id ?? 0)
    }
    tick()
    const t = setInterval(tick, POLL)
    return () => {
      alive = false
      clearInterval(t)
    }
  }, [])
}
