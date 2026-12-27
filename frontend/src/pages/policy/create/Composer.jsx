import { useLayoutEffect, useRef } from 'react'
import { MicButton } from '../../../components/intent/IntentAi'
import Icon from '../../../components/ui/Icon'

const MAX_HEIGHT = 180

// Ô nhập tin nhắn ở đáy trang: Enter để gửi, Shift+Enter xuống dòng
export default function Composer({ text, setText, busy, answering, onSend, onForm }) {
  const box = useRef(null)
  const spoken = useRef(null)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`
  }, [text])
  const sentence = text.trim()
  const send = (mode) => {
    if (!sentence || busy) return
    onSend(sentence, { text: sentence, source: spoken.current === text ? 'voice' : 'chat', ...(mode ? { mode } : {}) })
    spoken.current = null
    box.current?.focus()
  }
  return (
    <form className="chat-box" onSubmit={(e) => { e.preventDefault(); send() }}>
      <textarea ref={box} rows={1} autoFocus aria-label="Yêu cầu cấu hình" maxLength={2000} value={text}
        placeholder={answering ? 'Trả lời câu hỏi ở trên, hoặc nhập yêu cầu mới' : 'Nhập yêu cầu, ví dụ: Thoại tại CN2 đi MPLS, dự phòng Internet'}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
          e.preventDefault()
          send()
        }} />
      <div className="chat-box-tools">
        <button type="button" className="btn btn-ghost btn-sm" onClick={onForm}>Biểu mẫu</button>
        <button type="button" className="btn btn-ghost btn-sm" disabled={!sentence || busy} onClick={() => send('plan')}
          title="CD01: tách một câu nghiệp vụ nhiều việc thành kế hoạch nhiều intent">Phân rã</button>
        <span className="chat-box-gap" />
        <MicButton disabled={busy} onText={(t) => { spoken.current = t; setText(t) }} />
        <button type="submit" className="btn btn-sm" disabled={!sentence || busy}><Icon name="send" size={14} /> Gửi</button>
      </div>
    </form>
  )
}
