// So sánh tên máy theo số
export const hostSort = (a, b) => a.localeCompare(b, undefined, { numeric: true })
const NAME = /^\p{L}[\p{L}\p{N}_-]{0,29}$/u
const SUBNET = /^\d{1,3}(\.\d{1,3}){3}\/\d{1,2}$/

// Câu intent tạo LAN từ form
export function lanSentence(f) {
  const n = Number(f.newHosts) || 0
  if (!NAME.test(f.name) || !SUBNET.test(f.subnet) || (!f.hosts.length && !n)) return ''
  let s = `Tạo LAN ${f.name} ${f.subnet}`
  if (f.vlanId) s += ` VLAN ${f.vlanId}`
  if (f.hosts.length) s += ` cho ${[...f.hosts].sort(hostSort).join(', ')}`
  if (n) s += ` gồm ${n} host mới`
  if (f.newSwitch && f.switch) s += `, switch mới nối vào ${f.switch}`
  else if (n && f.switch) s += `, nối vào ${f.switch}`
  return s
}

// Form LAN trống
export const emptyLan = () => ({ name: '', subnet: '', vlanId: '', hosts: [], newHosts: '0', newSwitch: false, switch: '' })
