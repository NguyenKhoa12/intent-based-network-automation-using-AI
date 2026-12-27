import { useSyncExternalStore } from 'react'

const STORAGE_KEY = 'app_demo_data'
const VERSION = 1

// Dữ liệu mặc định của kho trên trình duyệt
function initialData() {
  return {
    version: VERSION,
    users: [],
    rolePermissions: null,
    scope: '',
    alertSummary: null,
    templates: [
      {
        id: 't1',
        name: 'Gán cổng access VLAN',
        body: 'ovs-vsctl set port {{port}} tag={{vlan_id}}\novs-vsctl set port {{port}} vlan_mode=access',
      },
      {
        id: 't2',
        name: 'Chặn lưu lượng giữa 2 host',
        body: 'ovs-ofctl add-flow {{switch}} "priority=200,ip,nw_src={{src_ip}},nw_dst={{dst_ip}},actions=drop"',
      },
    ],
    settings: {
      controller: { ip: '127.0.0.1', port: 6653 },
      defaultSwitch: 'ovs',
    },
  }
}

// Đọc kho dữ liệu đã lưu trên trình duyệt
function load() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const data = JSON.parse(raw)
      if (data.version === VERSION) {
        delete data.vlans
        delete data.intents
        for (const k of ['sites', 'wanLinks', 'policies', 'wanEvents', 'backups']) delete data[k]
        for (const k of ['alerts', 'logs', 'users', 'rolePermissions', 'alertSummary', 'measurements']) delete data[k]
        if (data.settings) delete data.settings.trafficThreshold
        return { ...initialData(), ...data, settings: { ...initialData().settings, ...data.settings } }
      }
    }
  } catch {
  }
  return initialData()
}

let state = load()
const listeners = new Set()

// Lưu kho dữ liệu vào trình duyệt (trừ dữ liệu từ backend)
function save() {
  try {
    const { users, rolePermissions, alertSummary, ...rest } = state // eslint-disable-line no-unused-vars
    localStorage.setItem(STORAGE_KEY, JSON.stringify(rest))
  } catch {
  }
}

// Trạng thái hiện tại của kho
export function getState() {
  return state
}

// Thay đổi dữ liệu: fn nhận state cũ, trả về state mới (không sửa trực tiếp state cũ)
export function setState(fn) {
  state = fn(state)
  save()
  listeners.forEach((l) => l())
}

// Đăng ký nghe thay đổi của kho
function subscribe(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

// Đọc một phần dữ liệu trong component, tự vẽ lại khi dữ liệu đổi.
export function useStore(selector) {
  return useSyncExternalStore(subscribe, () => selector(state))
}

// Mã ngẫu nhiên kèm tiền tố
export function newId(prefix) {
  return `${prefix}${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
}
