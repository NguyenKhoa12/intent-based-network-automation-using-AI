import { hostSort } from './lan'

// Địa chỉ IPv4 thành số
const ipNum = (ip) => ip.split('.').reduce((a, b) => a * 256 + Number(b), 0)

// Địa chỉ ip (có thể kèm /độ dài) có nằm trong dải net dạng CIDR không
export function inNet(ip, net) {
  if (!ip || !net) return false
  const [base, len] = net.split('/')
  const size = 2 ** (32 - Number(len ?? 32))
  return Math.floor(ipNum(ip.split('/')[0]) / size) === Math.floor(ipNum(base) / size)
}

// Dải /24 chứa địa chỉ của router (site không chia vùng)
const netOf = (ip) => `${ip.split('/')[0].split('.').slice(0, 3).join('.')}.0/24`

// Phân đoạn dựng sẵn của từng site: vùng của router biên (VLAN phòng ban, LAN nội bộ, Server Farm, DMZ) và máy trong mỗi vùng
export function day0Sites(nodes) {
  const hosts = (nodes ?? []).filter((n) => n.type === 'host')
  const routers = (nodes ?? []).filter((n) => n.type === 'router' && n.site && n.ha !== 'backup')
  const backupOf = Object.fromEntries((nodes ?? []).filter((n) => n.type === 'router' && n.ha === 'backup').map((n) => [n.site, n.id]))
  const coresOf = (r) => (nodes ?? []).filter((n) => n.l3core && n.l3edge === r.id).sort((a, b) => Number(!!b.l3master) - Number(!!a.l3master) || a.id.localeCompare(b.id)).map((n) => n.id)
  const pick = (test) => hosts.filter(test).map((h) => h.id).sort(hostSort)
  return routers
    .map((r) => {
      const zones = (r.zones ?? []).map((z) => ({
        ...z,
        hosts: pick((h) => (z.vlan != null ? h.vlan === z.vlan : h.vlan == null) && inNet(h.ip, z.net)),
      }))
      const flat = !zones.length && r.ip ? { net: netOf(r.ip), gw: r.ip.split('/')[0], hosts: pick((h) => inNet(h.ip, netOf(r.ip))) } : null
      return { site: r.site, hub: !!r.hub, router: r.id, label: r.label ?? r.id, backup: backupOf[r.site] ?? null, cores: coresOf(r), zones, flat }
    })
    .sort((a, b) => (a.hub === b.hub ? a.site.localeCompare(b.site) : a.hub ? -1 : 1))
}

// Phân đoạn dựng sẵn để vẽ khung trên sơ đồ: mỗi VLAN phòng ban một mục gộp mọi site, mỗi LAN không gắn tag một mục (số hiệu từ 4096)
export function day0Segments(sites, skip = new Set()) {
  const byVlan = new Map()
  const lans = []
  const keep = (hosts) => hosts.filter((h) => !skip.has(h))
  sites.forEach((s) => {
    s.zones.forEach((z) => {
      const members = keep(z.hosts)
      if (!members.length) return
      if (z.vlan != null) {
        const v = byVlan.get(z.vlan) ?? { vlanId: z.vlan, name: z.label, kind: 'vlan', members: [], sites: [], day0: true }
        v.members.push(...members)
        v.sites.push(s.site)
        byVlan.set(z.vlan, v)
      } else {
        lans.push({ name: s.hub ? z.label : `${z.label} ${s.site}`, subnet: z.net, zone: z.zone, members, sites: [s.site] })
      }
    })
    if (s.flat && keep(s.flat.hosts).length) lans.push({ name: `${s.site} (phẳng)`, subnet: s.flat.net, zone: 'flat', members: keep(s.flat.hosts), sites: [s.site] })
  })
  const vlans = [...byVlan.values()].sort((a, b) => a.vlanId - b.vlanId).map((v) => ({ ...v, members: v.members.sort(hostSort) }))
  return [...vlans, ...lans.map((l, i) => ({ ...l, vlanId: 4096 + i, kind: 'lan', untagged: true, day0: true }))]
}
