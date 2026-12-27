export const ASK_FORMS = ['vlan', 'qos', 'block', 'route', 'lan', 'acl', 'allow']
export const SERVICES = [
  ['', 'mọi lưu lượng', 'Mọi lưu lượng'], ['web', 'web', 'Web (HTTP/HTTPS)'], ['ssh', 'ssh', 'SSH'], ['ping', 'ping', 'Ping (ICMP)'],
  ['dns', 'DNS', 'DNS'], ['ftp', 'FTP', 'FTP'], ['rdp', 'remote desktop', 'Remote Desktop'], ['smb', 'chia sẻ file', 'Chia sẻ file (SMB)'],
  ['telnet', 'telnet', 'Telnet'],
]
export const ZONES = [
  ['acct', 'Kế toán'], ['sales', 'Kinh doanh'], ['hr', 'Nhân sự'], ['it', 'IT'], ['exec', 'Ban giám đốc'], ['voice', 'Thoại IP'],
  ['cctv', 'Camera'], ['print', 'Máy in'], ['guest', 'Khách (Wi-Fi)'], ['mgmt', 'Quản trị'], ['server', 'Server Farm'], ['dmz', 'DMZ'],
]
export const ALLOW_ACTS = [
  ['allow', 'Cho phép', 'Cho phép nguồn mở kết nối tới đích'],
  ['only', 'Chỉ cho phép', 'Chỉ cho phép nguồn này, chặn mọi nguồn khác (kể cả chính sách mặc định đang cho phép)'],
  ['deny', 'Chặn', 'Chặn nguồn mở kết nối tới đích (một chiều)'],
]
// Một phía của intent cho phép: "zone:acct" | "host:h12" -> chữ trong câu
export const allowSide = (v) => (v.startsWith('zone:') ? (ZONES.find(([k]) => k === v.slice(5))?.[1] ?? v.slice(5)) : v.slice(5))
// Một phía của ACL / một phân đoạn được định tuyến: "lan:KeToan" | "vlan:10" -> chữ trong câu
export const segText = (v) => (v.startsWith('lan:') ? `LAN ${v.slice(4)}` : `VLAN ${v.slice(5)}`)
// Giá trị ban đầu của form hỏi lại theo loại intent
export function askInitial({ type, params: p, suggest }) {
  const str = (v) => (v == null ? '' : String(v))
  if (type === 'lan') {
    return {
      type,
      lan: { name: p.name ?? '', subnet: p.subnet ?? '', vlanId: str(p.vlan_id), hosts: p.hosts ?? [], newHosts: str(p.new_hosts ?? 0), newSwitch: !!p.new_switch, switch: p.switch ?? '' },
    }
  }
  if (type === 'acl') {
    const side = (k) => (p[k] ? `lan:${p[k]}` : p[`${k}_vlan`] != null ? `vlan:${p[`${k}_vlan`]}` : '')
    return { type, f: { aclSrc: side('src'), aclDst: side('dst'), service: p.service ?? '' } }
  }
  if (type === 'allow') {
    const ref = (v) => (!v ? '' : /^h\d+$/.test(v) ? `host:${v}` : `zone:${v}`)
    return { type, f: { alSrc: ref(p.src), alDst: ref(p.dst), alSite: p.site ?? '', service: p.service ?? '', act: p.deny ? 'deny' : p.only ? 'only' : 'allow' } }
  }
  return {
    type,
    f: {
      vlanId: str(p.vlan_id ?? suggest?.vlan_id), name: p.name ?? '', members: p.hosts ?? [], src: p.src ?? '', dst: p.dst ?? '',
      rate: str(p.rate), min: str(p.min), priority: p.priority ?? '', lans: [...(p.lans ?? []).map((n) => `lan:${n}`), ...(p.vlans ?? []).map((v) => `vlan:${v}`)],
    },
  }
}

// Câu QoS từ biểu mẫu: chỉ nhắc phần người dùng điền (tối đa / bảo đảm / ưu tiên)
export function qosSentence(f, hosts) {
  const parts = [f.rate && `tối đa ${f.rate} Mbps`, f.min && `bảo đảm ${f.min} Mbps`, f.priority === 'high' && 'ưu tiên cao', f.priority === 'low' && 'ưu tiên thấp'].filter(Boolean)
  return `QoS cho ${hosts}: ${parts.join(', ')}`
}
