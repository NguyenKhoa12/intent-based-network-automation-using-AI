import { del, patch, post, request } from './http'

const BASE = '/api/chats'
const SEND_TIMEOUT = 20000

// Các phiên trò chuyện của tài khoản đang đăng nhập
export const listChats = (network) => request(`${BASE}?network=${encodeURIComponent(network)}`)
// Một phiên và mọi tin nhắn của nó
export const getChat = (sid) => request(`${BASE}/${sid}`)
// Gửi một tin nhắn; máy chủ lưu ngay rồi trả lời sau, gửi lại cùng client_id thì không lưu thêm
export const sendChat = (body) => post(`${BASE}/send`, body, { signal: AbortSignal.timeout(SEND_TIMEOUT) })
// Trả lời lại tin nhắn cuối chưa có câu trả lời
export const retryChat = (sid) => post(`${BASE}/${sid}/retry`)
// Đổi tên phiên
export const renameChat = (sid, title) => patch(`${BASE}/${sid}`, { title })
// Xóa phiên
export const deleteChat = (sid) => del(`${BASE}/${sid}`)
// Thao tác trên một câu trả lời: apply / cancel / recheck / run / goal
export const actOnChat = (sid, mid, action, body = {}) => post(`${BASE}/${sid}/messages/${mid}/${action}`, body)
