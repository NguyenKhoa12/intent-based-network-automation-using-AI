import { hostSort } from './lan'

// Tên switch LAN mới tạo (lanN)
export const isLanSwitch = (id) => /^lan\d+$/.test(id)

const ROLE_LABELS = {
  core: 'Core',
  distribution: 'Distribution',
  access: 'Access',
  border: 'Switch biên',
  single: 'Switch',
  wan: 'WAN',
}
export const ROLE_DESC = {
  core: 'Switch lõi (Core)',
  distribution: 'Switch phân phối (Distribution)',
  access: 'Switch truy cập (Access)',
  border: 'Switch biên (nối router biên vào lõi)',
  single: 'Switch',
  lan: 'Switch của LAN (do intent tạo)',
  wan: 'Router nhà mạng (PE): mỗi site một đoạn /30, đường hầm GRE đi qua',
  router: 'Router biên SD-WAN (CPE)',
  master: 'Router biên chính SD-WAN (VRRP: giữ gateway ảo, OSPF với router dự phòng)',
  backup: 'Router biên dự phòng (VRRP + OSPF, giữ đường 4G của trụ sở)',
  l3core: 'Định tuyến lớp 3 của switch lõi (SVI các VLAN, VRRP gateway ảo, OSPF với router biên, ACL liên VLAN)',
  spine: 'Spine của VXLAN Fabric (underlay lớp 3)',
  vtep: 'VTEP của VXLAN Fabric (đóng gói VLAN ↔ VNI cho leaf)',
  host: 'Host',
  controller: 'Controller',
}

// Tên vai trò ngắn cho ô bảng: tên dài thì bỏ phần giải thích sau dấu ":" hoặc trong ngoặc
export function roleShort(role, fallback) {
  const text = ROLE_DESC[role] ?? fallback
  if (!text || text.length <= 32) return text
  const cuts = [text.indexOf(' ('), text.indexOf(':')].filter((i) => i > 0)
  return cuts.length ? text.slice(0, Math.min(...cuts)) : text
}

const ICON_OF = { router: 'router', master: 'router', backup: 'router', l3core: 'l3switch', spine: 'l3switch', vtep: 'router', wan: 'cloud', internet: 'cloud', core: 'l3switch', distribution: 'l3switch', access: 'switch', border: 'switch', single: 'switch', lan: 'switch', switch: 'switch', host: 'pc', controller: 'controller' }
// Biểu tượng của nút theo vai trò
export const iconOf = (node, names) => ICON_OF[names.get(node.id)?.role ?? node.type] ?? 'pc'

export const SDWAN_CTL = 'sdwan-ctl'
// Router biên SD-WAN
const isSdwanRouter = (n) => n.type === 'router' && !!n.site
// Mạng có controller SDN / router SD-WAN không
export function controllerKinds(data) {
  const nodes = data?.nodes ?? []
  return { sdn: nodes.some((n) => n.type === 'controller'), sdwan: nodes.some(isSdwanRouter) }
}

// Dữ liệu cho sơ đồ: show = false thì bỏ controller và kết nối controller
export function withControllers(data, show) {
  if (!data) return data
  if (!show) return { ...data, nodes: data.nodes.filter((n) => n.type !== 'controller'), links: data.links.filter((l) => l.kind !== 'control') }
  const routers = data.nodes.filter(isSdwanRouter)
  if (!routers.length) return data
  return {
    ...data,
    nodes: [...data.nodes, { id: SDWAN_CTL, type: 'controller', label: 'SD-WAN Controller', virtual: true }],
    links: [...data.links, ...routers.map((r) => ({ source: SDWAN_CTL, target: r.id, kind: 'control', sdwan: true }))],
  }
}

// Liên kết theo chiều trên -> dưới: switch -> host; giữa hai switch giữ chiều như trong file topo
export function orientLinks(data) {
  const level = { controller: 0, router: 0.75, switch: 1, host: 2 }
  const typeOf = Object.fromEntries(data.nodes.map((n) => [n.id, n.type]))
  const wans = new Set(data.nodes.filter((n) => n.wan).map((n) => n.id))
  const l3 = new Set(data.nodes.filter((n) => n.l3core).map((n) => n.id))
  const levelOf = (id) => (wans.has(id) ? 0.5 : l3.has(id) ? 1.5 : level[typeOf[id]] ?? 2)
  const links = data.links
    .filter((l) => l.kind !== 'control')
    .map((l) => {
      const a = levelOf(l.source)
      const b = levelOf(l.target)
      const flip = a > b || (a === b && isLanSwitch(l.source) && !isLanSwitch(l.target))
      return flip ? { ...l, source: l.target, target: l.source } : l
    })

  const near = {}
  for (const l of links) {
    if (typeOf[l.source] !== 'switch' || typeOf[l.target] !== 'switch' || isLanSwitch(l.source) || isLanSwitch(l.target)) continue
    ;(near[l.source] ??= new Set()).add(l.target)
    ;(near[l.target] ??= new Set()).add(l.source)
  }
  const others = (a, b) => [...near[a]].filter((x) => x !== b).sort().join()
  const paired = pairedTops(near)
  const isPeer = (l) => near[l.source]?.has(l.target) && others(l.source, l.target) !== ''
    && (others(l.source, l.target) === others(l.target, l.source) || paired.has(`${l.source}|${l.target}`))
  return links.map((l) => (isPeer(l) ? { ...l, peer: true } : l))
}

// Thiết bị mất mọi liên kết (cách tính như cảnh báo "Thiết bị mất" ở backend) -> tập mã thiết bị
export function offlineNodes(data) {
  const up = new Set()
  const cut = new Set()
  for (const l of data?.links ?? []) {
    if (l.kind !== 'control') [l.source, l.target].forEach((id) => (l.up === false ? cut : up).add(id))
  }
  return new Set([...cut].filter((id) => !up.has(id)))
}

// Các cặp switch nối nhau theo hình vuông (hai switch dưới, hai switch trên) -> tập "a|b"
function pairedTops(near) {
  const out = new Set()
  for (const a of Object.keys(near)) {
    if (near[a].size !== 2) continue
    for (const b of near[a]) {
      if (near[b].size !== 2) continue
      const top = [...near[a]].find((x) => x !== b)
      const other = [...near[b]].find((x) => x !== a)
      if (top === other || !near[top].has(other) || near[top].size < 3 || near[other].size < 3) continue
      for (const [x, y] of [[a, b], [top, other]]) out.add(`${x}|${y}`).add(`${y}|${x}`)
    }
  }
  return out
}

// Bộ khung dạng cây của mạng có dự phòng, để xếp sơ đồ theo tầng: bỏ liên kết ngang hàng
export function backboneLinks(links) {
  const ups = {}
  for (const l of links) if (!l.peer) (ups[l.target] ??= []).push(l)
  const groups = {}
  for (const [id, list] of Object.entries(ups)) {
    list.sort((a, b) => hostSort(a.source, b.source))
    ;(groups[list.map((l) => l.source).join()] ??= []).push(id)
  }
  const keep = new Set()
  for (const ids of Object.values(groups)) {
    ids.sort(hostSort)
    ids.forEach((id, i) => keep.add(ups[id][Math.floor((i * ups[id].length) / ids.length)]))
  }
  return pairSideBySide(links, links.filter((l) => keep.has(l)))
}

// Hai switch nối nhau theo hình vuông: đặt cả cặp dưới cùng một switch trên để đứng cạnh nhau, chia đều các cặp cho hai switch trên (chỉ dùng để tính vị trí)
function pairSideBySide(links, kept) {
  const up = Object.fromEntries(kept.map((l) => [l.target, l.source]))
  const peers = links.filter((l) => l.peer).map((l) => [l.source, l.target].sort(hostSort))
  const tops = new Set(peers.map((p) => p.join('|')))
  const pairs = {}
  for (const pair of peers) {
    const key = pair.map((id) => up[id]).sort(hostSort).join('|')
    if (pair.every((id) => up[id]) && up[pair[0]] !== up[pair[1]] && tops.has(key)) (pairs[key] ??= []).push(pair)
  }
  const home = {}
  for (const [key, list] of Object.entries(pairs)) {
    const two = key.split('|')
    list.sort((a, b) => hostSort(a[0], b[0])).forEach((pair, i) => pair.forEach((id) => (home[id] = two[Math.floor((i * 2) / list.length)])))
  }
  return kept.map((l) => (home[l.target] ? { ...l, source: home[l.target] } : l))
}

// id -> { title, tech, role }.
export function deviceNames(data, segments = []) {
  const out = new Map()
  if (!data) return out
  const typeOf = Object.fromEntries(data.nodes.map((n) => [n.id, n.type]))
  const switches = data.nodes.filter((n) => n.type === 'switch').map((n) => n.id)
  const wans = new Set(data.nodes.filter((n) => n.wan).map((n) => n.id))
  const hasHost = new Set()
  const hasChild = new Set()
  const hasParent = new Set()
  const hasRouter = new Set()
  for (const l of orientLinks(data)) {
    if (typeOf[l.source] === 'switch' && typeOf[l.target] === 'host') hasHost.add(l.source)
    if (typeOf[l.source] === 'router' && typeOf[l.target] === 'switch') {
      hasParent.add(l.target)
      hasRouter.add(l.target)
    }
    if (typeOf[l.source] === 'switch' && typeOf[l.target] === 'switch' && !l.peer) {
      hasChild.add(l.source)
      hasParent.add(l.target)
    }
  }
  const roleOf = (id) => {
    if (wans.has(id)) return 'wan'
    if (isLanSwitch(id)) return 'lan'
    if (switches.filter((s) => !isLanSwitch(s) && !wans.has(s)).length === 1) return 'single'
    if (!hasParent.has(id)) return 'core'
    if (hasHost.has(id) && !hasChild.has(id)) return 'access'
    if (hasRouter.has(id) && !hasChild.has(id)) return 'border'
    return 'distribution'
  }

  const byRole = {}
  for (const id of [...switches].sort(hostSort)) (byRole[roleOf(id)] ??= []).push(id)

  for (const n of data.nodes) {
    const explicit = n.label && n.label !== n.id ? n.label : null
    if (n.type === 'switch') {
      const role = roleOf(n.id)
      let title = explicit
      if (!title && role === 'lan') {
        const seg = segments.find((v) => v.newSwitch === n.id)
        title = seg ? `Switch LAN ${seg.name}` : 'Switch LAN'
      } else if (!title) {
        const same = byRole[role]
        title = ROLE_LABELS[role] + (same.length > 1 ? ` ${same.indexOf(n.id) + 1}` : '')
      }
      out.set(n.id, { title, tech: n.id, role })
    } else {
      const ha = n.ha === 'backup' ? 'backup' : n.ha === 'master' ? 'master' : null
      out.set(n.id, { title: explicit ?? n.id, tech: n.id, role: n.wan ? 'wan' : n.l3core ? 'l3core' : ha ?? n.fabric ?? (n.internet ? 'internet' : n.type) })
    }
  }
  return out
}

// "PC 201 (h4)" khi có tên hiển thị, không thì "h4"
export function nameWithTech(names, id) {
  const d = names.get(id)
  return d && d.title !== id ? `${d.title} (${id})` : id
}

// DPID do runner.py gửi lên; bản runner cũ không gửi thì đoán theo cách Mininet đặt mặc định (s1 -> 0...01)
export function dpidOf(node) {
  if (node.dpid) return node.dpid
  const m = /^s(\d+)$/.exec(node.id)
  return m ? Number(m[1]).toString(16).padStart(16, '0') : '—'
}

// Flow do các intent đang áp dụng đã cài lên một switch: [{ intent, line }]
export function intentFlows(intents, sw) {
  return intents
    .filter((i) => i.status === 'applied')
    .flatMap((i) => i.commands.filter((l) => l.startsWith(`ovs-ofctl add-flow ${sw} `)).map((line) => ({ intent: `#${i.id} ${i.text}`, line })))
}
