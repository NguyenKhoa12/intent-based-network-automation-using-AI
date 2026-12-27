import { useEffect, useRef } from 'react'
import FixSuggestions from '../../../components/intent/FixSuggestions'
import { discard, resend, retry } from '../../../data/chats'
import { chatTime } from './chatText'
import GoalCard from './GoalCard'
import PlanCard from './PlanCard'
import ReadyCard from './ReadyCard'

const SLOW_AFTER = 12

// Câu của người dùng, bên phải; chưa tới máy chủ thì có nút gửi lại
function UserMessage({ m }) {
  return (
    <div className="chat-user">
      <div className="chat-user-text">{m.text}</div>
      {m.status === 'failed' ? (
        <div className="small text-danger chat-user-note" role="alert">
          Chưa gửi được: {m.error}{' '}
          <button type="button" className="link-btn" onClick={() => resend(m.client_id)}>Gửi lại</button>{' '}
          <button type="button" className="link-btn" onClick={() => discard(m.client_id)}>Bỏ, sửa lại câu</button>
        </div>
      ) : <div className="chat-time">{m.status === 'sending' ? 'Đang gửi...' : chatTime(m.time)}</div>}
    </div>
  )
}

// Các nút trả lời nhanh dưới câu hỏi lại
function Choices({ m, disabled, onChoice }) {
  if (!m.choices?.length || m.fixes?.length) return null
  return (
    <div className="chat-choices">
      {m.kind === 'invalid' && <span className="small muted">Gợi ý sửa:</span>}
      {m.choices.map((c, i) => (
        <button key={c.label + i} type="button" className="chip" disabled={disabled} title={c.hint || c.send} onClick={() => onChoice(m, i)}>{c.label}</button>
      ))}
    </div>
  )
}

// Câu trả lời của hệ thống theo từng loại
function BotMessage({ m, last, busy, canWrite, netParam, act }) {
  const locked = !last || !!busy || !canWrite
  if (m.kind === 'ready') return <ReadyCard m={m} busy={busy} canWrite={canWrite} netParam={netParam} onAct={act.onAct} />
  const ask = m.kind === 'ask' && last && canWrite
  return (
    <>
      {m.kind === 'invalid' || m.kind === 'error'
        ? <div className={'msg ' + (m.kind === 'error' ? 'msg-warning' : 'msg-error')} style={{ whiteSpace: 'pre-line' }}>{m.text}</div>
        : <div style={{ whiteSpace: 'pre-line' }}>{m.text}</div>}
      {m.kind === 'plan' && m.plan && <PlanCard m={m} busy={busy} canWrite={canWrite} netParam={netParam} onAct={act.onAct} onFill={act.onFill} canFill={act.canFill} />}
      {m.fixes?.length > 0 && <FixSuggestions fixes={m.fixes} disabled={locked} onUse={(_, i) => act.onFix(m, i)} />}
      {m.kind === 'goal' && m.goal && <GoalCard m={m} busy={busy} canWrite={canWrite} netParam={netParam} onAct={act.onAct} />}
      <Choices m={m} disabled={locked} onChoice={act.onChoice} />
      {ask && (
        <p className="small muted chat-hint">
          Trả lời ngay ở ô bên dưới{m.pending?.mode === 'fill' && act.canFill(m.pending.type) && (
            <>, hoặc <button type="button" className="link-btn" onClick={() => act.onFill(m.pending)}>điền bằng biểu mẫu</button></>
          )}.
        </p>
      )}
    </>
  )
}

// Dòng báo đang xử lý; lâu thì nhắc có thể rời trang
function Working({ elapsed = 0 }) {
  return (
    <div className="chat-bot muted" role="status">
      Đang phân tích{elapsed >= 3 ? ` (${Math.round(elapsed)} giây)` : ''}...
      {elapsed >= SLOW_AFTER && <div className="small">Bạn có thể sang trang khác, câu trả lời vẫn được lưu trong phiên này.</div>}
    </div>
  )
}

// Dòng hội thoại của phiên đang mở, tự cuộn xuống tin mới nhất
export default function Messages({ sid, messages, outbox, busy, canWrite, netParam, act }) {
  const end = useRef(null)
  const count = messages.length + outbox.length
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [sid, count, busy?.what])
  const last = messages.at(-1)
  const sending = outbox.some((m) => m.status === 'sending')
  const thinking = sending || busy?.what === 'chat'
  const lost = canWrite && !busy && !outbox.length && (last?.role === 'user' || last?.kind === 'error')
  return (
    <div className="chat-col" aria-live="polite">
      {messages.map((m, i) => (m.role === 'user' ? <UserMessage key={m.id} m={m} /> : (
        <div key={m.id} className="chat-bot">
          <BotMessage m={m} last={i === messages.length - 1 && !outbox.length} busy={busy} canWrite={canWrite} netParam={netParam} act={act} />
        </div>
      )))}
      {outbox.map((m) => <UserMessage key={m.client_id} m={m} />)}
      {thinking && <Working elapsed={busy?.elapsed} />}
      {lost && (
        <div className="chat-bot">
          {last.role === 'user' && <div className="msg msg-warning">Tin nhắn này chưa có câu trả lời, có thể máy chủ vừa khởi động lại.</div>}
          <button type="button" className="btn btn-ghost btn-sm mt" onClick={() => retry(sid)}>Gửi lại</button>
        </div>
      )}
      <div ref={end} />
    </div>
  )
}
