import { useEffect, useSyncExternalStore } from 'react'
import { actOnChat, deleteChat, getChat, listChats, renameChat, retryChat, sendChat } from '../api/chats'
import { refreshIntents } from '../api/intents'
import { toast } from '../components/ui/toast'
import { newId } from './store'

const POLL_MS = 1000
const LIST_EVERY = 4
const RELOADED = 'Trang vừa tải lại nên chưa rõ tin này đã tới máy chủ chưa.'

const listeners = new Set()
let state = blank('', '')

// Trạng thái trống của trang trò chuyện cho một tài khoản trên một mạng
function blank(who, network) {
  return { who, network, sessions: null, error: '', open: null, slot: 1, logs: {}, outbox: [], drafts: {} }
}

// Khóa lưu tạm trên trình duyệt (riêng từng tài khoản, mất khi đóng tab)
const keepKey = (s) => `app_chat:${s.who}:${s.network}`

// Đổi trạng thái, lưu phiên đang mở / câu đang gõ / tin chưa gửi được, báo cho trang
function set(change) {
  state = { ...state, ...change }
  try {
    const { open, drafts, outbox } = state
    sessionStorage.setItem(keepKey(state), JSON.stringify({ open, drafts, outbox }))
  } catch {
  }
  listeners.forEach((l) => l())
}

// Đọc phần đã lưu tạm trên trình duyệt
function restore(who, network) {
  const fresh = blank(who, network)
  try {
    const kept = JSON.parse(sessionStorage.getItem(keepKey(fresh)) ?? 'null')
    if (!kept) return fresh
    const outbox = (kept.outbox ?? []).map((e) => (e.status === 'sending' ? { ...e, slot: 1, status: 'failed', error: RELOADED } : { ...e, slot: 1 }))
    return { ...fresh, open: kept.open ?? null, drafts: kept.drafts ?? {}, outbox }
  } catch {
    return fresh
  }
}

// Đăng ký nghe thay đổi
function subscribe(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

// Phiên đang xem còn đúng là của tài khoản và mạng này không (đổi tài khoản giữa chừng thì bỏ kết quả cũ)
const same = (s) => s.who === state.who && s.network === state.network

// Tải danh sách phiên
async function loadSessions() {
  const at = state
  try {
    const r = await listChats(at.network)
    if (same(at)) set({ sessions: r.sessions, error: '' })
  } catch (e) {
    if (same(at)) set({ error: e.message })
  }
}

// Thay một phiên trong danh sách (chưa có thì thêm lên đầu)
function putSession(session) {
  const list = state.sessions ?? []
  return list.some((s) => s.id === session.id) ? list.map((s) => (s.id === session.id ? session : s)) : [session, ...list]
}

// Tải tin nhắn của một phiên; phiên vừa xử lý xong thì làm mới danh sách phiên và intent
async function loadLog(sid) {
  const at = state
  try {
    const r = await getChat(sid)
    if (!same(at)) return
    const was = state.logs[sid]?.busy
    const got = new Set(r.messages.map((m) => m.client_id).filter(Boolean))
    set({
      logs: { ...state.logs, [sid]: { messages: r.messages, busy: r.busy } },
      outbox: state.outbox.filter((e) => !got.has(e.client_id)),
      sessions: putSession(r.session),
      error: '',
    })
    if (was && !r.busy && was.what !== 'chat') refreshIntents()
  } catch (e) {
    if (!same(at)) return
    if (e.status === 404) {
      if (state.open === sid) {
        set({ open: null })
        toast('Không có phiên trò chuyện này, hoặc phiên thuộc tài khoản khác', 'error')
      }
      loadSessions()
    } else {
      set({ error: e.message })
    }
  }
}

// Mở trang trò chuyện của một tài khoản; wanted: mã phiên ghi trên địa chỉ
function enter(who, network, wanted) {
  if (state.who !== who || state.network !== network) state = restore(who, network)
  if (wanted) state = { ...state, open: wanted }
  set({})
  loadSessions()
  if (state.open != null) loadLog(state.open)
}

let ticks = 0
let polling = false
// Hỏi lại phiên đang xử lý mỗi giây, danh sách thưa hơn
async function poll() {
  if (polling || !state.network) return
  polling = true
  ticks += 1
  try {
    if (state.open != null && (state.logs[state.open]?.busy || (state.error && !state.logs[state.open]))) await loadLog(state.open)
    if (ticks % LIST_EVERY === 0 && (state.error || state.sessions?.some((s) => s.busy && s.id !== state.open))) await loadSessions()
  } finally {
    polling = false
  }
}

// Dữ liệu trò chuyện của tài khoản đang đăng nhập; rời trang thì dữ liệu vẫn giữ, máy chủ vẫn xử lý tiếp
export function useChats(who, network, wanted) {
  const s = useSyncExternalStore(subscribe, () => state)
  useEffect(() => {
    if (!who || !network) return undefined
    enter(who, network, wanted)
    const t = setInterval(poll, POLL_MS)
    return () => clearInterval(t)
  }, [who, network]) // eslint-disable-line react-hooks/exhaustive-deps
  return s.who === who && s.network === network ? s : null
}

// Bắt đầu phiên mới (phiên chỉ được tạo khi gửi câu đầu tiên)
export function newChat() {
  const sending = state.outbox.some((e) => e.sid == null && e.slot === state.slot && e.status === 'sending')
  set({ open: null, slot: sending ? state.slot + 1 : state.slot })
}

// Mở một phiên đã có
export function openChat(sid) {
  set({ open: sid })
  loadLog(sid)
}

const draftKey = () => state.open ?? 'new'
// Lưu câu đang gõ dở của phiên đang mở
export function setDraft(text) {
  set({ drafts: { ...state.drafts, [draftKey()]: text } })
}

// Đưa một tin lên máy chủ
async function deliver(entry) {
  const at = state
  try {
    const r = await sendChat({ network: at.network, session: entry.sid, client_id: entry.client_id, ...entry.payload })
    if (!same(at)) return
    const sid = r.session.id
    const old = state.logs[sid]?.messages ?? []
    const mine = entry.sid == null && state.open == null && state.slot === entry.slot
    set({
      logs: { ...state.logs, [sid]: { messages: old.some((m) => m.id === r.message.id) ? old : [...old, r.message], busy: r.busy } },
      outbox: state.outbox.filter((e) => e.client_id !== entry.client_id),
      sessions: putSession(r.session),
      ...(mine ? { open: sid } : {}),
    })
    if (!r.busy) loadLog(sid)
  } catch (e) {
    if (same(at)) set({ outbox: state.outbox.map((x) => (x.client_id === entry.client_id ? { ...x, status: 'failed', error: e.message } : x)) })
  }
}

// Gửi tin nhắn: hiện ngay trên trang rồi mới đưa lên máy chủ; text là chữ hiện trong khung người dùng
export function sendMessage(text, payload, fresh = false) {
  if (fresh) newChat()
  const entry = { client_id: newId('m') + newId(''), sid: state.open, slot: state.slot, text, payload, status: 'sending', error: '', time: Date.now() / 1000 }
  set({ outbox: [...state.outbox, entry] })
  deliver(entry)
}

// Gửi lại tin chưa tới máy chủ (giữ nguyên mã nên không bị lưu hai lần)
export function resend(clientId) {
  const entry = state.outbox.find((e) => e.client_id === clientId)
  if (!entry || entry.status === 'sending') return
  set({ outbox: state.outbox.map((e) => (e.client_id === clientId ? { ...e, status: 'sending', error: '' } : e)) })
  deliver(entry)
}

// Bỏ tin chưa gửi được, đưa câu đã gõ trở lại ô nhập
export function discard(clientId) {
  const entry = state.outbox.find((e) => e.client_id === clientId)
  set({
    outbox: state.outbox.filter((e) => e.client_id !== clientId),
    drafts: entry?.payload.text ? { ...state.drafts, [draftKey()]: entry.payload.text } : state.drafts,
  })
}

// Chạy một thao tác của phiên trên máy chủ rồi theo dõi tới khi xong
async function follow(sid, call) {
  const at = state
  try {
    const r = await call()
    if (same(at) && state.logs[sid]) set({ logs: { ...state.logs, [sid]: { ...state.logs[sid], busy: r.busy ?? null } } })
    if (!r.busy) await loadLog(sid)
    return null
  } catch (e) {
    toast(e.message, 'error')
    await loadLog(sid)
    return e
  }
}

// Trả lời lại tin nhắn cuối
export const retry = (sid) => follow(sid, () => retryChat(sid))

// Áp dụng, hủy, xem trước lại hoặc tạo kế hoạch của một câu trả lời; bản xem trước đã cũ thì tự xem trước lại
export async function act(sid, mid, action, body) {
  const e = await follow(sid, () => actOnChat(sid, mid, action, body))
  if (e?.data?.stale) await follow(sid, () => actOnChat(sid, mid, 'recheck'))
}

// Đổi tên phiên
export async function rename(sid, title) {
  try {
    const r = await renameChat(sid, title)
    set({ sessions: putSession(r.session) })
  } catch (e) {
    toast(e.message, 'error')
  }
}

// Xóa phiên
export async function remove(sid) {
  try {
    await deleteChat(sid)
    const logs = { ...state.logs }
    delete logs[sid]
    set({ logs, sessions: (state.sessions ?? []).filter((s) => s.id !== sid), open: state.open === sid ? null : state.open })
  } catch (e) {
    toast(e.message, 'error')
  }
}
