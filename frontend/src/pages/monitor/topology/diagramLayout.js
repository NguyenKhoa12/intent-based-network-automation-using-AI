import dagre from '@dagrejs/dagre'
import { backboneLinks, orientLinks } from '../../../utils/devices'
import { hostSort } from '../../../utils/lan'

export const NODE_W = 160
export const NODE_H = 82
export const PAD = 8
export const HEAD = 22
export const GAP_X = 34
export const GAP_Y = 64
export const FRAME_COLORS = ['#2563eb', '#16a34a', '#d97706', '#9333ea', '#dc2626', '#0891b2', '#64748b']
export const EMPTY_LAYOUT = { positions: {}, frames: [], notes: [] }

// Mạng dạng cây (mỗi thiết bị một nút cha): xếp theo thứ tự tên (tòa A trước B, tầng 1 trước tầng 2)
export function treeLayout(data, links, childOrder) {
  const ids = data.nodes.filter((n) => n.type !== 'controller').map((n) => n.id)
  const parent = {}
  const kids = {}
  for (const l of links) {
    if (l.target in parent) return null
    parent[l.target] = l.source
    ;(kids[l.source] ??= []).push(l.target)
  }
  Object.values(kids).forEach((c) => c.sort(childOrder))
  const width = {}
  const seen = new Set()
  const measure = (id) => {
    if (seen.has(id)) return false
    seen.add(id)
    const c = kids[id] ?? []
    if (!c.every(measure)) return false
    width[id] = Math.max(NODE_W, c.reduce((s, k) => s + width[k], 0) + GAP_X * (c.length - 1))
    return true
  }
  const roots = ids.filter((id) => !(id in parent)).sort(hostSort)
  if (!roots.every(measure) || seen.size !== ids.length) return null

  const ctls = data.nodes.filter((n) => n.type === 'controller').map((n) => n.id)
  const top = ctls.length ? NODE_H + GAP_Y : 0
  const pos = {}
  const place = (id, x0, depth) => {
    pos[id] = { x: x0 + (width[id] - NODE_W) / 2, y: top + depth * (NODE_H + GAP_Y) }
    const c = kids[id] ?? []
    let x = x0 + (width[id] - (c.reduce((s, k) => s + width[k], 0) + GAP_X * (c.length - 1))) / 2
    for (const k of c) {
      place(k, x, depth + 1)
      x += width[k] + GAP_X
    }
  }
  let x = 0
  for (const r of roots) {
    place(r, x, 0)
    x += width[r] + GAP_X * 2
  }
  const total = x - GAP_X * 2
  ctls.forEach((c, i) => (pos[c] = { x: (total - ctls.length * (NODE_W + GAP_X) + GAP_X) / 2 + i * (NODE_W + GAP_X), y: 0 }))
  return pos
}

// Không thu về dạng cây được: để dagre tự xếp
export function dagreLayout(data, links) {
  const g = new dagre.graphlib.Graph()
  g.setGraph({ rankdir: 'TB', nodesep: GAP_X, ranksep: GAP_Y })
  g.setDefaultEdgeLabel(() => ({}))
  data.nodes.forEach((n) => g.setNode(n.id, { width: NODE_W, height: NODE_H }))
  links.forEach((l) => g.setEdge(l.source, l.target))
  dagre.layout(g)
  return Object.fromEntries(data.nodes.map((n) => [n.id, { x: g.node(n.id).x - NODE_W / 2, y: g.node(n.id).y - NODE_H / 2 }]))
}

// Vị trí tự động.
export function autoPositions(data, { tree, backbone, links, childOrder }) {
  if (data.nodes.some((n) => n.wan)) {
    const groups = siteGroups(data)
    return groups.length > 1 ? siteLayout(data, groups, childOrder) : dagreLayout(data, links)
  }
  return treeLayout(data, tree, childOrder) ?? treeLayout(data, backbone, childOrder) ?? dagreLayout(data, links)
}

const COL_GAP = 140
const WAN_ORDER = ['mpls', 'internet', 'lte']
const ROW_GAP = 120

// Xếp một vùng như một mạng riêng (cây / bộ khung cây / dagre), dời về gốc (0, 0).
function blockLayout(data, ids, childOrder) {
  const set = new Set(ids)
  const sub = { nodes: data.nodes.filter((n) => set.has(n.id)), links: data.links.filter((l) => l.kind !== 'control' && set.has(l.source) && set.has(l.target)) }
  const tree = orientLinks(sub)
  const p = treeLayout(sub, tree, childOrder) ?? treeLayout(sub, backboneLinks(tree), childOrder) ?? dagreLayout(sub, tree)
  const xs = Object.values(p).map((v) => v.x)
  const ys = Object.values(p).map((v) => v.y)
  const [x0, y0] = [Math.min(...xs), Math.min(...ys)]
  return {
    pos: Object.fromEntries(Object.entries(p).map(([id, v]) => [id, { x: v.x - x0, y: v.y - y0 }])),
    w: Math.max(...xs) + NODE_W - x0,
    h: Math.max(...ys) + NODE_H - y0,
  }
}

// Mạng SD-WAN nhiều vùng: vùng lẻ ở cột trái, vùng chẵn ở cột phải, nhà mạng ở cột giữa
export function siteLayout(data, groups, childOrder) {
  const blocks = groups.map((g) => blockLayout(data, g.ids, childOrder))
  const inGroup = new Set(groups.flatMap((g) => g.ids))
  const ctls = data.nodes.filter((n) => n.type === 'controller').map((n) => n.id)
  const wanRank = (n) => WAN_ORDER.indexOf(n.wan) + 1 || WAN_ORDER.length + 1
  const wans = data.nodes.filter((n) => n.wan).sort((a, b) => wanRank(a) - wanRank(b) || hostSort(a.id, b.id)).map((n) => n.id)
  const rest = data.nodes.filter((n) => !inGroup.has(n.id) && !n.wan && n.type !== 'controller').map((n) => n.id).sort(hostSort)

  const colW = [0, 1].map((c) => Math.max(0, ...blocks.filter((_, i) => i % 2 === c).map((b) => b.w)))
  const rows = Math.ceil(blocks.length / 2)
  const rowH = Array.from({ length: rows }, (_, r) => Math.max(...blocks.slice(2 * r, 2 * r + 2).map((b) => b.h)))
  const top = ctls.length ? NODE_H + ROW_GAP : 0
  const midX = colW[0] + COL_GAP
  const colX = [0, midX + NODE_W + COL_GAP]
  const pos = {}
  let y = top
  rowH.forEach((h, r) => {
    blocks.slice(2 * r, 2 * r + 2).forEach((b, c) => {
      const dx = colX[c] + (colW[c] - b.w) / 2
      const dy = y + (h - b.h) / 2
      for (const [id, v] of Object.entries(b.pos)) pos[id] = { x: dx + v.x, y: dy + v.y }
    })
    y += h + ROW_GAP
  })
  const height = Math.max(y - ROW_GAP - top, NODE_H * wans.length)
  wans.forEach((id, k) => (pos[id] = { x: midX, y: top + ((height - NODE_H) * (k + 0.5)) / wans.length }))
  rest.forEach((id, k) => (pos[id] = { x: midX, y: top + height + ROW_GAP + k * (NODE_H + GAP_Y) }))
  ctls.forEach((id, k) => (pos[id] = { x: midX + (k - (ctls.length - 1) / 2) * (NODE_W + GAP_X), y: 0 }))
  return pos
}

// Vị trí cuối cùng: vị trí người dùng đã kéo; thiết bị chưa có thì giữ khoảng cách tới thiết bị cha như bố cục tự động
export function mergePositions(auto, saved, tree) {
  if (!saved || !Object.keys(saved).length) return auto
  const parent = {}
  for (const l of tree) if (!(l.target in parent)) parent[l.target] = l.source
  const out = {}
  const busy = new Set()
  const get = (id) => {
    if (out[id]) return out[id]
    const s = saved[id]
    if (s) return (out[id] = { x: s[0], y: s[1] })
    const p = parent[id]
    if (p && auto[p] && auto[id] && !busy.has(id)) {
      busy.add(id)
      const pp = get(p)
      busy.delete(id)
      return (out[id] = { x: pp.x + auto[id].x - auto[p].x, y: pp.y + auto[id].y - auto[p].y })
    }
    return (out[id] = auto[id])
  }
  Object.keys(auto).forEach(get)
  return out
}

// Khung phân đoạn: host cùng phân đoạn dưới cùng một switch, đứng sát nhau
export function segmentGroups(tree, typeOf, pos, segId) {
  const kids = {}
  const placed = new Set()
  for (const l of tree) {
    if (typeOf[l.source] === 'switch' && typeOf[l.target] === 'host' && !placed.has(l.target)) {
      placed.add(l.target)
      ;(kids[l.source] ??= []).push(l.target)
    }
  }
  const near = (a, b) => Math.abs(pos[a].x - pos[b].x) <= NODE_W + GAP_X + 2 && Math.abs(pos[a].y - pos[b].y) <= NODE_H + GAP_Y / 2
  const out = []
  for (const [sw, hosts] of Object.entries(kids)) {
    const bySeg = {}
    for (const h of hosts) if (segId(h) != null && pos[h]) (bySeg[segId(h)] ??= []).push(h)
    for (const [seg, list] of Object.entries(bySeg)) {
      const root = Object.fromEntries(list.map((h) => [h, h]))
      const find = (h) => (root[h] === h ? h : (root[h] = find(root[h])))
      list.forEach((a, i) => list.slice(i + 1).forEach((b) => near(a, b) && (root[find(a)] = find(b))))
      const groups = {}
      list.forEach((h) => (groups[find(h)] ??= []).push(h))
      for (const g of Object.values(groups)) {
        g.sort(hostSort)
        out.push({ id: `frame:${sw}:${seg}:${g[0]}`, sw, seg, hosts: g })
      }
    }
  }
  return out
}

// Hình chữ nhật bao các thiết bị (lề margin, chừa head phía trên cho tiêu đề)
export function boundsOf(ids, pos, margin = PAD, head = HEAD) {
  const ps = ids.map((id) => pos[id]).filter(Boolean)
  if (!ps.length) return null
  const x = Math.min(...ps.map((p) => p.x)) - margin
  const y = Math.min(...ps.map((p) => p.y)) - margin - head
  return { x, y, w: Math.max(...ps.map((p) => p.x)) + NODE_W + margin - x, h: Math.max(...ps.map((p) => p.y)) + NODE_H + margin - y }
}

// Các vùng mạng (campus / site): bỏ switch nhà mạng (wan) và controller, phần còn lại nối nhau thành từng vùng
export function siteGroups(data) {
  const skip = new Set(data.nodes.filter((n) => n.wan || n.type === 'controller').map((n) => n.id))
  const ids = data.nodes.map((n) => n.id).filter((id) => !skip.has(id))
  const root = Object.fromEntries(ids.map((id) => [id, id]))
  const find = (id) => (root[id] === id ? id : (root[id] = find(root[id])))
  for (const l of data.links) {
    if (l.kind === 'control' || !(l.source in root) || !(l.target in root)) continue
    root[find(l.source)] = find(l.target)
  }
  const groups = {}
  ids.forEach((id) => (groups[find(id)] ??= []).push(id))
  const byId = Object.fromEntries(data.nodes.map((n) => [n.id, n]))
  return Object.values(groups)
    .filter((g) => g.length > 1)
    .map((g) => {
      g.sort(hostSort)
      const routers = g.map((id) => byId[id]).filter((n) => n.type === 'router' && n.site)
      const router = routers.find((n) => n.ha !== 'backup') ?? routers[0] ?? null
      return { key: router?.id ?? g[0], ids: g, router }
    })
    .sort((a, b) => hostSort(a.key, b.key))
}

// Khung bao từng vùng mạng theo vị trí hiện tại.
export function campusFrames(data, pos, names, frames = []) {
  const groups = siteGroups(data)
  if (groups.length < 2) return frames
  const old = Object.fromEntries(frames.filter((f) => f.group).map((f) => [f.group, f]))
  const made = groups.flatMap((g, i) => {
    const b = boundsOf(g.ids, pos, 24, 28)
    if (!b) return []
    const title = g.router ? `${g.router.site} — ${names.get(g.router.id)?.title ?? g.router.id}` : `Vùng ${i + 1}`
    const prev = old[g.key]
    return [{ id: `campus:${g.key}`, ...b, title: prev?.title ?? title, color: prev?.color ?? FRAME_COLORS[i % FRAME_COLORS.length], group: g.key, ...(prev?.label && { label: prev.label }) }]
  })
  return [...frames.filter((f) => !f.group), ...made]
}

// Khung campus luôn bao vừa mọi thiết bị của vùng đó theo vị trí hiện tại
export function fitCampusFrames(frames, groups, pos) {
  const ids = Object.fromEntries(groups.map((g) => [g.key, g.ids]))
  return frames.map((f) => {
    const b = f.group && ids[f.group] ? boundsOf(ids[f.group], pos, 24, 28) : null
    return b ? { ...f, ...b, fitted: true } : f
  })
}

// Thêm khung cho chi nhánh mới (có router biên, chưa có khung) khi bố cục đã có khung campus
export function addMissingCampusFrames(frames, groups, pos, names) {
  const framed = new Set(frames.filter((f) => f.group).map((f) => f.group))
  if (!framed.size) return frames
  const used = new Set(frames.map((f) => f.color))
  const made = groups.filter((g) => g.router && !framed.has(g.key)).flatMap((g, i) => {
    const b = boundsOf(g.ids, pos, 24, 28)
    if (!b) return []
    const color = FRAME_COLORS.find((c) => !used.has(c)) ?? FRAME_COLORS[(framed.size + i) % FRAME_COLORS.length]
    used.add(color)
    return [{ id: `campus:${g.key}`, ...b, title: `${g.router.site} — ${names.get(g.router.id)?.title ?? g.router.id}`, color, group: g.key }]
  })
  return made.length ? [...frames, ...made] : frames
}

// Chú thích màu khung campus: [{ key, label, color }] — tên site (CN1, HQ...) của router biên, không có thì tên khung
export function campusLegend(frames, groups) {
  if (groups.length < 2) return []
  const framed = Object.fromEntries(frames.filter((f) => f.group).map((f) => [f.group, f]))
  return groups.filter((g) => framed[g.key]).map((g) => ({ key: g.key, color: framed[g.key].color, label: g.router?.site ?? framed[g.key].title ?? g.key }))
}

// Bố cục từ backend (có thể null / thiếu trường) -> dạng đầy đủ
export const normalizeLayout = (l) => ({ positions: l?.positions ?? {}, frames: l?.frames ?? [], notes: l?.notes ?? [] })
