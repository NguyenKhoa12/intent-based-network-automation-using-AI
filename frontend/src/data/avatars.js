import { useEffect, useState, useSyncExternalStore } from 'react'
import { avatarVersions, fetchAvatar } from '../api/nms'

const INTERVAL = 60000
let versions = null
let timer = null
const listeners = new Set()
const loading = new Map()
const loaded = new Map()

// Báo cho mọi ảnh đại diện đang hiện rằng danh sách phiên bản đã đổi
function notify() {
  listeners.forEach((l) => l())
}

// Tải danh sách ai có ảnh đại diện (tên đăng nhập viết thường -> phiên bản ảnh)
async function tick() {
  try {
    const { items } = await avatarVersions()
    versions = Object.fromEntries(Object.entries(items ?? {}).map(([k, v]) => [k.toLowerCase(), v]))
  } catch {
    versions = versions ?? {}
  }
  notify()
}

// Người theo dõi đầu tiên bắt đầu tải định kỳ, người cuối cùng rời thì dừng
function subscribe(listener) {
  listeners.add(listener)
  if (listeners.size === 1) {
    tick()
    timer = setInterval(tick, INTERVAL)
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      clearInterval(timer)
      timer = null
    }
  }
}

// Không theo dõi gì (ảnh đã biết phiên bản từ chỗ khác)
function noSubscribe() {
  return () => {}
}

// Ghi ngay phiên bản ảnh mới của một tài khoản sau khi đổi / xóa ảnh để các trang hiện đúng ảnh
export function setAvatarVersion(username, version) {
  if (!versions || !username) return
  versions = { ...versions, [username.toLowerCase()]: version ?? null }
  notify()
}

// Phiên bản ảnh đại diện của mọi tài khoản có ảnh; enabled = false thì không tải
export function useAvatarVersions(enabled = true) {
  return useSyncExternalStore(enabled ? subscribe : noSubscribe, () => (enabled ? versions : null))
}

// Tải ảnh một lần cho mỗi phiên bản, trả về blob URL (null nếu không tải được)
function loadImage(username, version, key) {
  if (!loading.has(key)) {
    loading.set(
      key,
      fetchAvatar(username, version).then(
        (blob) => {
          const url = blob ? URL.createObjectURL(blob) : null
          if (url) loaded.set(key, url)
          else loading.delete(key)
          return url
        },
        () => {
          loading.delete(key)
          return null
        },
      ),
    )
  }
  return loading.get(key)
}

// Đường dẫn ảnh đại diện để gắn vào <img>; null khi tài khoản chưa có ảnh hoặc ảnh đang tải
export function useAvatarImage(username, version) {
  const key = username && version ? `${username.toLowerCase()}:${version}` : ''
  const [got, setGot] = useState(null)
  useEffect(() => {
    if (!key || loaded.has(key)) return undefined
    let alive = true
    loadImage(username, version, key).then((url) => {
      if (alive) setGot({ key, url })
    })
    return () => {
      alive = false
    }
  }, [key, username, version])
  if (!key) return null
  return loaded.get(key) ?? (got?.key === key ? got.url : null)
}
