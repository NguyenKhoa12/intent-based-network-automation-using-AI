// Tên hiển thị của một phân đoạn mạng (LAN riêng hoặc VLAN) trả về từ /api/intents (danh sách vlans)
export function segmentLabel(v, { long = false } = {}) {
  if (!v) return 'LAN mặc định'
  if (v.kind === 'lan') return long ? `LAN ${v.name} (${v.subnet}${v.untagged ? ', không gắn tag' : `, VLAN ${v.vlanId}`})` : `LAN ${v.name}`
  return `VLAN ${v.vlanId}${v.name ? (long ? ` (${v.name})` : ` · ${v.name}`) : ''}`
}
