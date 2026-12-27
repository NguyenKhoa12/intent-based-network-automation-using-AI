import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { SuggestionChips } from '../../../components/intent/IntentAi'
import Icon from '../../../components/ui/Icon'
import Modal from '../../../components/ui/Modal'
import { useNetworkNodes } from '../../../api/useNetworkNodes'
import { useAuth } from '../../../auth/useAuth'
import { useCan } from '../../../auth/useCan'
import { act, sendMessage, setDraft, useChats } from '../../../data/chats'
import { useScope } from '../../../data/scope'
import { useIntentView } from '../../../data/useIntentView'
import { chatTime } from './chatText'
import Composer from './Composer'
import IntentForm from './IntentForm'
import { ASK_FORMS } from './formText'
import Messages from './Messages'
import SessionList from './SessionList'

// Phân đoạn LAN / VLAN đang có, để chọn trong biểu mẫu
const segmentsOf = (data) => (data?.vlans ?? []).map((v) => (v.kind === 'lan'
  ? { value: `lan:${v.name}`, label: `LAN ${v.name}` }
  : { value: `vlan:${v.vlanId}`, label: `VLAN ${v.vlanId}${v.name ? ` (${v.name})` : ''}` }))

// Nội dung khi mở phiên mới: gợi ý câu đầu tiên
function Welcome({ network, text, canWrite, onPick }) {
  if (!canWrite) return <div className="chat-col"><p className="muted">Chọn một phiên ở bên trái để đọc lại.</p></div>
  return (
    <div className="chat-col chat-welcome">
      <h2>Bạn muốn cấu hình gì?</h2>
      <p className="muted">Viết yêu cầu bằng tiếng Việt. Hệ thống hỏi lại phần còn thiếu, cho xem trước lệnh và phép kiểm chứng, bạn bấm Áp dụng thì mạng mới thay đổi.</p>
      <SuggestionChips network={network} text={text} onPick={onPick} />
    </div>
  )
}

const FOLD_KEY = 'app_chat_list_folded'
// Danh sách phiên có đang thu nhỏ không (đọc từ trình duyệt)
function readFolded() {
  try {
    return localStorage.getItem(FOLD_KEY) === '1'
  } catch {
    return false
  }
}

// Trang Tạo intent: trò chuyện với hệ thống, mỗi tài khoản có các phiên riêng lưu trên máy chủ
export default function CreateIntentPage() {
  const { user } = useAuth()
  const { data, key, netParam } = useIntentView()
  const scope = useScope()
  const canWrite = useCan('config.write') && !scope.readOnly
  const [params, setParams] = useSearchParams()
  const chats = useChats(user?.username, key, Number(params.get('session')) || null)
  const nodes = useNetworkNodes(key, !!data?.is_running)
  const [form, setForm] = useState(null)
  const [listOpen, setListOpen] = useState(false)
  const [folded, setFolded] = useState(readFolded)
  const toggleList = () => {
    const next = !folded
    setFolded(next)
    try {
      localStorage.setItem(FOLD_KEY, next ? '1' : '0')
    } catch {
    }
  }

  const open = chats?.open ?? null
  const log = open != null ? chats?.logs[open] : null
  const messages = log?.messages ?? []
  const outbox = (chats?.outbox ?? []).filter((e) => (open != null ? e.sid === open : e.sid == null && e.slot === chats.slot))
  const busy = log?.busy ?? null
  const waiting = !!busy || outbox.some((e) => e.status === 'sending')
  const text = chats?.drafts[open ?? 'new'] ?? ''
  const session = chats?.sessions?.find((s) => s.id === open) ?? null
  const last = messages.at(-1)

  const wanted = params.get('session')
  useEffect(() => {
    if (!chats || (open == null ? !wanted : wanted === String(open))) return
    setParams((p) => {
      const n = new URLSearchParams(p)
      if (open == null) n.delete('session')
      else n.set('session', open)
      return n
    }, { replace: true })
  }, [chats, open, wanted, setParams])

  const incoming = params.get('intent')
  const handled = useRef(null)
  useEffect(() => {
    if (!incoming || !chats || !canWrite || handled.current === incoming) return
    handled.current = incoming
    setParams((p) => {
      const n = new URLSearchParams(p)
      n.delete('intent')
      n.delete('session')
      return n
    }, { replace: true })
    sendMessage(incoming, { text: incoming, source: 'suggestion' }, true)
  }, [incoming, chats, canWrite, setParams])

  const checked = useRef(new Set())
  useEffect(() => {
    if (!canWrite || busy || open == null || !last?.stale || checked.current.has(last.id)) return
    checked.current.add(last.id)
    act(open, last.id, 'recheck')
  }, [canWrite, busy, open, last])

  const send = (sentence, payload) => {
    setDraft('')
    sendMessage(sentence, payload)
  }
  const actions = {
    onAct: (mid, action, body) => act(open, mid, action, body),
    onChoice: (m, index) => sendMessage(m.choices[index].label, { choice: { message: m.id, index } }),
    onFix: (m, index) => sendMessage(m.fixes[index].edit_id ? `Sửa intent #${m.fixes[index].edit_id}: ${m.fixes[index].text}` : m.fixes[index].text, { fix: { message: m.id, index } }),
    onFill: (ask) => setForm({ ask }),
    canFill: (type) => type === 'sdwan' || ASK_FORMS.includes(type),
  }

  if (!chats) return <div className="page"><p className="muted">{data?.error ? `Không tải được: ${data.error} Đang thử lại...` : 'Đang tải...'}</p></div>
  const empty = open == null && !outbox.length
  return (
    <div className={'chat-page' + (listOpen ? ' list-open' : '') + (folded ? ' folded' : '')}>
      <SessionList sessions={chats.sessions} open={open} error={chats.error} canWrite={canWrite} collapsed={folded && !listOpen} onToggle={toggleList} onPicked={() => setListOpen(false)} />
      <section className="chat-main" aria-label="Hội thoại">
        <header className="chat-head">
          <button type="button" className="btn btn-ghost btn-sm chat-list-btn" aria-expanded={listOpen} onClick={() => setListOpen((v) => !v)}>
            <Icon name="menu" size={14} /> Các phiên
          </button>
          <h2>{session?.title ?? 'Phiên trò chuyện mới'}</h2>
          {session && <span className="small muted nowrap">Bắt đầu lúc {chatTime(session.started_at)}</span>}
        </header>
        <div className="chat-scroll">
          {chats.error && open != null && !log && <div className="chat-col"><div className="msg msg-error">{chats.error}</div></div>}
          {empty ? <Welcome network={key} text={text} canWrite={canWrite} onPick={(s, full) => (full ? send(s, { text: s, source: 'suggestion' }) : setDraft(s))} />
            : <Messages sid={open} messages={messages} outbox={outbox} busy={busy} canWrite={canWrite} netParam={netParam} act={actions} />}
        </div>
        <div className="chat-foot">
          <div className="chat-col">
            {canWrite ? (
              <Composer key={open ?? 'new'} text={text} setText={setDraft} busy={waiting} answering={last?.kind === 'ask'} onSend={send} onForm={() => setForm({ ask: null })} />
            ) : (
              <p className="small muted">{scope.readOnly ? 'Bạn chỉ có quyền xem chi nhánh đang chọn nên không tạo được intent ở đây.' : 'Tài khoản này không có quyền thay đổi cấu hình nên chỉ đọc được các phiên đã có.'}</p>
            )}
          </div>
        </div>
      </section>
      {form && (
        <Modal title={form.ask ? 'Điền phần còn thiếu' : 'Tạo intent bằng biểu mẫu'} wide onClose={() => setForm(null)}>
          <IntentForm ask={form.ask} network={key} hosts={nodes.hosts} switches={nodes.switches} sites={nodes.sites} segments={segmentsOf(data)} disabled={waiting}
            onClose={() => setForm(null)} onSubmit={(s) => { setForm(null); sendMessage(s, { text: s, source: 'form' }) }} />
        </Modal>
      )}
    </div>
  )
}
