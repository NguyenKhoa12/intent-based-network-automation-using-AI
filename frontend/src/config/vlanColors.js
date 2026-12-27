export const VLAN_PALETTE = {
  light: ['#2a78d6', '#eb6834', '#1baf7a'],
  dark: ['#3987e5', '#d95926', '#199e70'],
}
export const VLAN_OTHER = '#94a3b8'
export const LAN_COLOR = '#64748b'

// VLAN (theo thứ tự ID) -> màu.
export function vlanColorMap(vlans, theme) {
  const palette = VLAN_PALETTE[theme === 'dark' ? 'dark' : 'light']
  return new Map(vlans.map((v, i) => [v.vlanId, palette[i] ?? VLAN_OTHER]))
}

// Nền nhạt pha từ màu VLAN (chữ vẫn dùng màu chữ thường để dễ đọc)
export const tint = (color, pct = 18) => `color-mix(in srgb, ${color} ${pct}%, var(--surface))`

const DAY0_COLORS = { 30: '#2563eb', 40: '#db2777', 50: '#0891b2', 60: '#ea580c', 70: '#7c3aed', 80: '#16a34a', 90: '#a16207', 99: '#dc2626', 100: '#65a30d', 110: '#c026d3' }

// Màu của VLAN dựng sẵn theo số VLAN (mỗi phòng ban một màu cố định)
export const day0Color = (vlan) => (vlan == null ? LAN_COLOR : DAY0_COLORS[vlan] ?? `hsl(${(vlan * 47) % 360} 55% 46%)`)

const UNTAGGED_COLORS = { server: '#0f766e', dmz: '#b45309', flat: '#64748b', lan: '#64748b' }

// Màu của một phân đoạn dựng sẵn (VLAN phòng ban theo số VLAN, LAN không gắn tag theo vùng)
export const day0SegColor = (v) => (v.untagged ? UNTAGGED_COLORS[v.zone] ?? LAN_COLOR : day0Color(v.vlanId))
