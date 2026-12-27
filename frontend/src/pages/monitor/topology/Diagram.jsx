import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { applyNodeChanges, Background, Controls, Handle, NodeResizeControl, NodeResizer, Panel, Position, ReactFlow, useReactFlow, useStore } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Link } from 'react-router-dom'
import { getLayout, saveLayout } from '../../../api/networks'
import DeviceIcon from '../../../components/network/DeviceIcon'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { useTheme } from '../../../theme/theme'
import { tint, VLAN_OTHER } from '../../../config/vlanColors'
import { backboneLinks, iconOf, orientLinks } from '../../../utils/devices'
import {
  addMissingCampusFrames, autoPositions, boundsOf, campusFrames, campusLegend, EMPTY_LAYOUT, fitCampusFrames, FRAME_COLORS, HEAD, mergePositions, NODE_H, NODE_W, normalizeLayout, PAD, segmentGroups, siteGroups,
} from './diagramLayout'
import { flowProps } from './flowEffect'
import { hostSort } from '../../../utils/lan'
import { segmentLabel } from '../../../utils/segment'
import DeviceInfo from '../../../components/network/DeviceInfo'

const TRAFFIC_COLOR = '#16a34a'
const CONTROL_COLOR = '#94a3b8'
const SDWAN_CTL_COLOR = '#8b5cf6'
const ICON_LABELS = [
  ['cloud', 'Đường WAN (nhà mạng) / Internet'],
  ['router', 'Router'],
  ['l3switch', 'Switch Core / Distribution'],
  ['switch', 'Switch Access / biên'],
  ['pc', 'Host'],
  ['controller', 'Controller'],
]
const LEGEND_KEY = 'topo-legend-open'
const FRAME_PREFIX = 'uf:'
const NOTE_PREFIX = 'note:'
// Mã ngẫu nhiên cho phần tử sơ đồ
const newId = (kind) => `${kind}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`

// Nhãn độ trễ khứ hồi của đường WAN (số đo SLA gần nhất): "14,6 ms" hoặc "mất kết nối"
function rttText(r) {
  if (!r) return null
  if (r.up === false || r.latency == null) return 'WAN mất kết nối'
  return `${r.latency.toLocaleString('vi-VN', { maximumFractionDigits: 1 })} ms${r.loss ? ` · mất ${r.loss.toLocaleString('vi-VN')}%` : ''}`
}

// Kiểu đường nối: đứt nét xám = kết nối controller, đứt nét đỏ = liên kết xuống; dây WAN ghi độ trễ về trụ sở
function edgeStyle(l, flow) {
  if (l.kind === 'control') return { style: { stroke: l.sdwan ? SDWAN_CTL_COLOR : CONTROL_COLOR, strokeDasharray: '2 4', strokeWidth: 1.5 } }
  if (l.up === false) return { style: { stroke: '#b42318', strokeDasharray: '5 4', strokeWidth: 2 } }
  const rtt = rttText(l.wan_rtt)
  const text = { labelStyle: { fill: 'var(--text)', fontSize: 11 }, labelBgStyle: { fill: 'var(--surface)' } }
  if (typeof l.mbps !== 'number') return rtt ? { label: rtt, ...text } : {}
  const busy = l.mbps >= 0.05
  const label = [rtt, busy ? `${l.mbps.toFixed(l.mbps >= 10 ? 1 : 2)} Mbps` : null].filter(Boolean).join(' · ')
  return {
    style: busy ? { stroke: TRAFFIC_COLOR, strokeWidth: 2 + Math.min(6, 2 * Math.log10(1 + l.mbps)) } : { strokeWidth: 2 },
    label: label || undefined,
    ...text,
    ...(busy && flow ? flowProps(l) : {}),
  }
}

// Nút thiết bị trên sơ đồ
function DeviceNode({ data }) {
  return (
    <div className={'topo-node' + (data.offline ? ' offline' : '')} style={data.style}>
      <Handle type="target" position={Position.Top} isConnectable={false} />
      <Handle type="source" position={Position.Bottom} isConnectable={false} />
      <DeviceIcon kind={data.icon} accent={data.accent} />
      {data.offline && <span className="topo-offline">Mất kết nối</span>}
      <div className="topo-node-text" style={data.labelStyle}>
        <div className="topo-node-title" title={data.title}>{data.title}</div>
        {data.sub && <div className="topo-node-sub">{data.sub}</div>}
      </div>
    </div>
  )
}

// Khung phân đoạn (VLAN / LAN) trên sơ đồ
function SegmentFrame({ data }) {
  return (
    <div className="topo-frame" style={{ '--seg': data.color, '--seg-tint': tint(data.color, 8) }}>
      <span className="topo-frame-title" title={data.title}>{data.title}</span>
    </div>
  )
}

// Sơ đồ thu nhỏ (mạng lớn: mức phóng ~0.2) thì tiêu đề, viền khung phóng ngược lại để vẫn đọc được và nắm kéo được
const useInverseZoom = () => useStore((s) => 1 / Math.min(s.transform[2], 1))

// Tay nắm kéo chéo ở góc phải dưới của khung / ghi chú: luôn hiện khi đang sửa sơ đồ (không cần chọn trước)
function ResizeGrip({ id, data, minWidth, minHeight }) {
  if (!data.editing) return null
  return (
    <NodeResizeControl position="bottom-right" className="topo-grip" minWidth={minWidth} minHeight={minHeight} onResizeEnd={(_, p) => data.onResize(id, p)}>
      <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
        <path d="M14 5 5 14M14 9.5 9.5 14" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" fill="none" />
      </svg>
    </NodeResizeControl>
  )
}

const LABEL_POSITIONS = [
  ['top-left', '↖', 'Trên, bên trái'], ['top', '↑', 'Trên, ở giữa'], ['top-right', '↗', 'Trên, bên phải'],
  ['left', '←', 'Bên trái, ngoài khung'], ['center', '•', 'Chính giữa, trong khung'], ['right', '→', 'Bên phải, ngoài khung'],
  ['bottom-left', '↙', 'Dưới, bên trái'], ['bottom', '↓', 'Dưới, ở giữa'], ['bottom-right', '↘', 'Dưới, bên phải'],
]

// Khung người dùng vẽ: kéo bằng thanh tiêu đề (thiết bị, ghi chú nằm trong khung đi theo; giữ Alt để chỉ dời khung)
function UserFrame({ id, data, selected }) {
  const k = useInverseZoom()
  return (
    <div className={'topo-uframe' + (data.editing ? ' editing' : '')} style={{ '--fc': data.color, '--fc-tint': tint(data.color, 6), '--k': k }}>
      <NodeResizer isVisible={data.editing && selected && !data.fitted} minWidth={80} minHeight={60} color={data.color} onResizeEnd={(_, p) => data.onResize(id, p)} />
      {!data.fitted && <ResizeGrip id={id} data={data} minWidth={80} minHeight={60} />}
      <div className={`topo-uframe-head pos-${data.label ?? 'top-left'}`} title={data.editing ? 'Kéo để di chuyển khung cùng thiết bị bên trong (giữ Alt: chỉ dời khung); bấm để đổi tên, màu' : data.title}>{data.title || 'Khung'}</div>
    </div>
  )
}

// Ghi chú trên sơ đồ
function NoteNode({ id, data, selected }) {
  const k = useInverseZoom()
  return (
    <div className={'topo-note' + (data.editing ? ' editing' : '')} style={{ '--fc': data.color, '--fc-tint': tint(data.color, 14), '--k': k }}>
      <NodeResizer isVisible={data.editing && selected} minWidth={60} minHeight={30} color={data.color} onResizeEnd={(_, p) => data.onResize(id, p)} />
      <ResizeGrip id={id} data={data} minWidth={60} minHeight={30} />
      {data.text || (data.editing ? 'Ghi chú — bấm để sửa nội dung' : '')}
    </div>
  )
}

const FIT = { padding: { top: '40px', right: '5%', bottom: '40px', left: '5%' } }

const NODE_TYPES = { device: DeviceNode, segment: SegmentFrame, uframe: UserFrame, note: NoteNode }
// Tên khung phân đoạn
const frameTitle = (v) => (v.kind === 'lan' ? `LAN ${v.name} · ${v.subnet}` : `VLAN ${v.vlanId}${v.name ? ` · ${v.name}` : ''}`)

// Dựng nút và cạnh của sơ đồ từ dữ liệu mạng và bố cục đã lưu
function buildGraph(data, { names, offline, segmentOf, selected, tree, typeOf, links, pos, layout, editing, onResize, flow }) {
  const segId = (h) => segmentOf(h)?.vlan.vlanId ?? null
  const frameNodes = segmentGroups(tree, typeOf, pos, segId).map((f) => {
    const b = boundsOf(f.hosts, pos, PAD, HEAD)
    const s = segmentOf(f.hosts[0])
    return {
      id: f.id,
      type: 'segment',
      position: { x: b.x, y: b.y },
      style: { width: b.w, height: b.h },
      data: { title: frameTitle(s.vlan), color: s.color },
      selectable: false,
      draggable: false,
      focusable: false,
      zIndex: -1,
    }
  })

  const deviceNodes = data.nodes.map((n) => {
    const d = names.get(n.id) ?? { title: n.id }
    const s = n.type === 'host' ? segmentOf(n.id) : null
    const ip = n.type === 'host' ? (n.ip ?? '').split('/')[0] : ''
    const sub = n.type === 'controller'
      ? (n.virtual ? 'Backend IBN · chọn đường, đo SLA' : `${n.id} · OpenFlow`)
      : [d.title !== n.id && n.id, ip].filter(Boolean).join(' · ')
    return {
      id: n.id,
      type: 'device',
      position: pos[n.id],
      style: { width: NODE_W, height: NODE_H },
      data: {
        icon: iconOf(n, names),
        title: d.title,
        sub,
        accent: s?.color,
        offline: offline.has(n.id),
        labelStyle: s ? { background: tint(s.color, 22), borderColor: s.color } : undefined,
        style: { boxShadow: selected === n.id ? '0 0 0 3px var(--primary-soft), 0 0 0 5px var(--primary)' : undefined },
      },
    }
  })

  const item = (f, prefix, type, extra) => ({
    id: prefix + f.id,
    type,
    position: { x: f.x, y: f.y },
    width: f.w,
    height: f.h,
    data: { color: f.color, editing, onResize, ...extra },
    selectable: editing,
    draggable: editing,
    focusable: editing,
  })
  const userFrames = layout.frames.map((f) => ({ ...item(f, FRAME_PREFIX, 'uframe', { title: f.title, label: f.label, loose: f.loose, fitted: f.fitted }), dragHandle: '.topo-uframe-head', zIndex: -2, style: { pointerEvents: 'none' } }))
  const notes = layout.notes.map((n) => ({ ...item(n, NOTE_PREFIX, 'note', { text: n.text }), zIndex: 1, style: editing ? undefined : { pointerEvents: 'none' } }))

  const edges = links.map((l, i) => ({ id: `e${i}`, type: 'straight', source: l.source, target: l.target, ...edgeStyle(l, flow) }))
  return { nodes: [...userFrames, ...frameNodes, ...deviceNodes, ...notes], edges }
}

// Chú thích sơ đồ, thu gọn được (nhớ lựa chọn trên máy này)
function Legend({ isLive, flow, segments, icons, control, campuses, wanRtt }) {
  const [open, setOpen] = useState(() => localStorage.getItem(LEGEND_KEY) !== '0')
  const toggle = () => {
    localStorage.setItem(LEGEND_KEY, open ? '0' : '1')
    setOpen(!open)
  }
  const head = (
    <button type="button" className="legend-toggle" aria-expanded={open} onClick={toggle} title={open ? 'Thu gọn chú thích' : 'Mở chú thích'}>
      <span className={'gtable-chev' + (open ? ' open' : '')}><Icon name="chevronRight" size={14} /></span>
      Chú thích
      {!open && <span className="legend-count">({ICON_LABELS.filter(([kind]) => icons.has(kind)).length} loại thiết bị, {segments.length} phân đoạn)</span>}
    </button>
  )
  if (!open) return <div className="topo-legend closed" aria-label="Chú thích">{head}</div>
  return (
    <div className="topo-legend" aria-label="Chú thích">
      {head}
      {ICON_LABELS.filter(([kind]) => icons.has(kind)).map(([kind, label]) => (
        <div className="legend-item" key={kind}><DeviceIcon kind={kind} size={24} />{label}</div>
      ))}
      {isLive && (
        <>
          <div className="legend-item"><span className="legend-line" style={{ borderColor: TRAFFIC_COLOR, borderTopWidth: 3, borderTopStyle: flow ? 'dashed' : 'solid' }} />{flow ? 'Đang có lưu lượng (Mbps càng cao nét chạy càng nhanh, theo chiều nhiều dữ liệu hơn)' : 'Đang có lưu lượng'}</div>
          <div className="legend-item"><span className="legend-line" style={{ borderColor: '#b42318', borderTopStyle: 'dashed' }} />Liên kết mất</div>
          <div className="legend-item offline"><DeviceIcon kind="pc" size={24} />Thiết bị mất kết nối</div>
        </>
      )}
      {wanRtt && <div className="legend-item" title="Số đo SLA gần nhất của SD-WAN (ping từ router chi nhánh tới trụ sở, mỗi vài giây)">Số ms trên dây WAN: độ trễ khứ hồi chi nhánh ↔ trụ sở</div>}
      {control.sdn && <div className="legend-item"><span className="legend-line" style={{ borderColor: CONTROL_COLOR, borderTopStyle: 'dotted' }} />Kết nối SDN controller (OpenFlow)</div>}
      {control.sdwan && <div className="legend-item"><span className="legend-line" style={{ borderColor: SDWAN_CTL_COLOR, borderTopStyle: 'dotted' }} />Điều khiển SD-WAN (chính sách, SLA)</div>}
      {campuses.length > 0 && <div className="legend-item legend-sep">Campus:</div>}
      {campuses.map((c) => (
        <div className="legend-item" key={c.key}>
          <span className="legend-swatch" style={{ background: tint(c.color, 22), border: `2px solid ${c.color}` }} />
          {c.label}
        </div>
      ))}
      <div className="legend-item legend-sep">Ctrl + lăn chuột: phóng to / thu nhỏ</div>
      {segments.length > 0 && <div className="legend-item legend-sep">Phân đoạn (khung nét đứt):</div>}
      {segments.map((x) => (
        <div className="legend-item" key={x.vlan.vlanId}>
          <span className="legend-swatch" style={{ background: tint(x.color, 22), border: `2px solid ${x.color}` }} />
          {segmentLabel(x.vlan, { long: x.vlan.kind === 'lan' })}
        </div>
      ))}
    </div>
  )
}

// Thanh công cụ trên sơ đồ (góc trên trái).
function EditBar({ editing, dirty, busy, canCampus, onStart, onAdd, onCampus, onAuto, onCancel, onSave }) {
  const { screenToFlowPosition } = useReactFlow()
  const dom = useStore((s) => s.domNode)
  const center = () => {
    const r = dom?.getBoundingClientRect()
    return r ? screenToFlowPosition({ x: r.left + r.width / 2, y: r.top + r.height / 2 }) : { x: 0, y: 0 }
  }
  if (!editing) {
    return (
      <Panel position="top-left">
        <button type="button" className="btn btn-ghost btn-sm topo-edit-btn" onClick={onStart} title="Kéo thiết bị, vẽ khung, ghi chú rồi lưu bố cục cho mạng này">
          <Icon name="edit" size={15} /> Sửa sơ đồ
        </button>
      </Panel>
    )
  }
  return (
    <Panel position="top-left" className="topo-editbar" aria-label="Sửa sơ đồ">
      <button type="button" className="btn btn-ghost btn-sm" onClick={() => onAdd('frame', center())}><Icon name="plus" size={14} /> Khung</button>
      <button type="button" className="btn btn-ghost btn-sm" onClick={() => onAdd('note', center())}><Icon name="plus" size={14} /> Ghi chú</button>
      {canCampus && (
        <button type="button" className="btn btn-ghost btn-sm" onClick={onCampus} title="Vẽ (hoặc vẽ lại) khung bao từng campus / site theo vị trí hiện tại">
          <Icon name="topology" size={14} /> Khung theo campus
        </button>
      )}
      <button type="button" className="btn btn-ghost btn-sm" onClick={onAuto} title="Bỏ vị trí đã kéo, xếp lại thiết bị tự động (giữ khung, ghi chú)">
        <Icon name="refresh" size={14} /> Xếp lại tự động
      </button>
      <span className="topo-editbar-sep" />
      <button type="button" className="btn btn-ghost btn-sm" onClick={onCancel} disabled={busy}>Hủy</button>
      <button type="button" className="btn btn-sm" onClick={onSave} disabled={busy || !dirty}><Icon name="check" size={14} /> {busy ? 'Đang lưu...' : 'Lưu bố cục'}</button>
      <span className="topo-editbar-hint">Kéo thiết bị để sắp xếp · Kéo tiêu đề khung: dời cả khung lẫn thiết bị bên trong (giữ Alt: chỉ dời khung) · Bấm tiêu đề khung / ghi chú để sửa, kéo góc để đổi kích thước · Shift + kéo chuột: chọn nhiều · Lăn chuột: phóng to / thu nhỏ</span>
    </Panel>
  )
}

// Bảng sửa khung / ghi chú đang chọn
function ItemEditor({ kind, item, onChange, onDelete, onClose }) {
  const isFrame = kind === 'frame'
  return (
    <aside className="topo-panel" aria-label={isFrame ? 'Sửa khung' : 'Sửa ghi chú'}>
      <div className="topo-panel-head">
        <h3>{isFrame ? 'Khung' : 'Ghi chú'}</h3>
        <button type="button" className="icon-btn" aria-label="Đóng" onClick={onClose}><Icon name="x" size={16} /></button>
      </div>
      <div className="card-body">
        {isFrame ? (
          <div className="field">
            <label htmlFor="uf-title">Tên khung</label>
            <input id="uf-title" className="input" maxLength={120} value={item.title} onChange={(e) => onChange({ title: e.target.value })} />
          </div>
        ) : (
          <div className="field">
            <label htmlFor="note-text">Nội dung</label>
            <textarea id="note-text" className="input" rows={5} maxLength={1000} value={item.text} onChange={(e) => onChange({ text: e.target.value })} />
          </div>
        )}
        {isFrame && (
          <div className="field">
            <span className="field-label">Vị trí tên khung</span>
            <div className="label-pos" role="group" aria-label="Vị trí tên khung">
              {LABEL_POSITIONS.map(([pos, mark, text]) => (
                <button
                  key={pos}
                  type="button"
                  className="label-pos-btn"
                  title={text}
                  aria-label={text}
                  aria-pressed={(item.label ?? 'top-left') === pos}
                  onClick={() => onChange({ label: pos === 'top-left' ? undefined : pos })}
                >
                  {mark}
                </button>
              ))}
            </div>
          </div>
        )}
        <div className="field">
          <span className="field-label">Màu</span>
          <div className="color-swatches" role="group" aria-label="Màu">
            {FRAME_COLORS.map((c) => (
              <button key={c} type="button" className="color-swatch" style={{ background: c }} aria-label={`Màu ${c}`} aria-pressed={c === item.color} onClick={() => onChange({ color: c })} />
            ))}
          </div>
        </div>
        <button type="button" className="btn btn-ghost btn-danger btn-sm" onClick={onDelete}><Icon name="trash" size={14} /> Xóa {isFrame ? 'khung' : 'ghi chú'}</button>
      </div>
    </aside>
  )
}

// Vùng vẽ sơ đồ (React Flow): kéo thả, chọn, thu phóng
function Flow({ graph, editing, fitSignal, onSelect, onPick, onMoved, children }) {
  const theme = useTheme()
  const wrap = useRef(null)
  const [flow, setFlow] = useState(null)
  const [nodes, setNodes] = useState(graph.nodes)
  const [prevGraph, setPrevGraph] = useState(graph)
  if (graph !== prevGraph) {
    setPrevGraph(graph)
    setNodes((prev) => {
      const old = new Map(prev.map((n) => [n.id, n]))
      return graph.nodes.map((n) => {
        const p = old.get(n.id)
        if (!p) return n
        const keep = p.dragging ? { position: p.position, dragging: true } : p.resizing ? { position: p.position, width: p.width, height: p.height, resizing: true } : {}
        return { ...n, measured: p.measured, selected: p.selected, ...keep }
      })
    })
  }
  const onNodesChange = useCallback((changes) => {
    setNodes((ns) => applyNodeChanges(changes, ns))
    const moved = changes.filter((c) => c.type === 'position' && c.position && !c.dragging)
    if (moved.length) onMoved(moved)
  }, [onMoved])

  const group = useRef(null)
  const onNodeDragStart = useCallback((event, node) => {
    group.current = null
    if (!editing || node.type !== 'uframe' || node.data.loose || event.altKey || !flow) return
    const size = (n) => ({ w: n.measured?.width ?? n.width ?? 0, h: n.measured?.height ?? n.height ?? 0 })
    const f = { ...node.position, ...size(node) }
    const within = (x, y) => x >= f.x && x <= f.x + f.w && y >= f.y && y <= f.y + f.h
    const items = new Map()
    for (const n of flow.getNodes()) {
      if (n.id === node.id || n.selected || !['device', 'note', 'uframe'].includes(n.type)) continue
      const { w, h } = size(n)
      const { x, y } = n.position
      if (within(x, y) && within(x + w, y + h)) items.set(n.id, { x, y })
    }
    if (items.size) group.current = { id: node.id, start: { ...node.position }, items }
  }, [editing, flow])
  const moveGroup = useCallback((node, done) => {
    const g = group.current
    if (!g || g.id !== node.id) return null
    const dx = node.position.x - g.start.x
    const dy = node.position.y - g.start.y
    const at = (p) => ({ x: p.x + dx, y: p.y + dy })
    setNodes((ns) => ns.map((n) => (g.items.has(n.id) ? { ...n, position: at(g.items.get(n.id)), dragging: !done } : n)))
    return [...g.items].map(([id, p]) => ({ id, position: at(p) }))
  }, [])
  const onNodeDrag = useCallback((_, node) => moveGroup(node, false), [moveGroup])
  const onNodeDragStop = useCallback((_, node) => {
    const moved = moveGroup(node, true)
    group.current = null
    if (moved) onMoved(moved)
  }, [moveGroup, onMoved])

  const nodeKey = graph.nodes.filter((n) => n.type === 'device').map((n) => n.id).join(',')
  useEffect(() => {
    if (!flow) return
    const t = setTimeout(() => flow.fitView({ ...FIT, duration: 150 }), 100)
    return () => clearTimeout(t)
  }, [flow, nodeKey, fitSignal])

  useEffect(() => {
    if (!flow || !wrap.current || editing) return
    let timer
    const ro = new ResizeObserver(() => {
      clearTimeout(timer)
      timer = setTimeout(() => flow.fitView({ ...FIT, duration: 150 }), 250)
    })
    ro.observe(wrap.current)
    return () => {
      clearTimeout(timer)
      ro.disconnect()
    }
  }, [flow, editing])

  return (
    <div ref={wrap} className={editing ? 'topo-editing' : undefined} style={{ width: '100%', height: '100%' }}>
      <ReactFlow
        nodes={nodes}
        edges={graph.edges}
        nodeTypes={NODE_TYPES}
        onNodesChange={onNodesChange}
        onNodeDragStart={onNodeDragStart}
        onNodeDrag={onNodeDrag}
        onNodeDragStop={onNodeDragStop}
        onMoveStart={() => wrap.current?.classList.add('topo-moving')}
        onMoveEnd={() => wrap.current?.classList.remove('topo-moving')}
        fitView
        fitViewOptions={FIT}
        minZoom={0.1}
        onInit={setFlow}
        nodesDraggable={editing}
        nodesConnectable={false}
        deleteKeyCode={null}
        elevateNodesOnSelect={false}
        snapToGrid={editing}
        snapGrid={[10, 10]}
        colorMode={theme === 'dark' ? 'dark' : 'light'}
        zoomOnScroll={editing}
        preventScrolling={editing}
        onNodeClick={(_, n) => {
          if (n.type === 'device') {
            onSelect(n.id)
            onPick(null)
          } else if (editing && (n.type === 'uframe' || n.type === 'note')) {
            onPick(n.id)
          }
        }}
        onPaneClick={() => {
          onSelect(null)
          onPick(null)
        }}
      >
        <Background />
        <Controls showInteractive={false} />
        {children}
      </ReactFlow>
    </div>
  )
}

// Sơ đồ mạng: dữ liệu, bố cục đã lưu, chỉnh sửa
export default function Diagram({ data, isLive, vlans, intents, names, offline, colors, showSegments, flow, viewKey, networkKey, canEdit, scoped = false }) {
  const [selected, setSelected] = useState(null)
  const [saved, setSaved] = useState({ key: null, layout: EMPTY_LAYOUT, ok: false })
  const [draftBox, setDraftBox] = useState({ key: null, layout: null })
  const draft = draftBox.key === networkKey ? draftBox.layout : null
  const setDraft = useCallback(
    (next) => setDraftBox((b) => ({ key: networkKey, layout: typeof next === 'function' ? next(b.key === networkKey ? b.layout : null) : next })),
    [networkKey],
  )
  const [picked, setPicked] = useState(null)
  const [busy, setBusy] = useState(false)
  const [fitSignal, setFitSignal] = useState(0)

  useEffect(() => {
    if (!networkKey) return
    let alive = true
    getLayout(networkKey)
      .then((r) => alive && setSaved({ key: networkKey, layout: normalizeLayout(r.layout), ok: true }))
      .catch(() => alive && setSaved({ key: networkKey, layout: EMPTY_LAYOUT, ok: false }))
    return () => {
      alive = false
    }
  }, [networkKey])
  const savedLayout = saved.key === networkKey ? saved.layout : EMPTY_LAYOUT
  const editing = draft !== null
  const layout = draft ?? savedLayout

  const segs = useMemo(() => (showSegments ? vlans.filter((v) => v.members.length).map((v) => ({ vlan: v, color: colors.get(v.vlanId) ?? VLAN_OTHER })) : []), [vlans, colors, showSegments])
  const segmentOf = useCallback((h) => segs.find((x) => x.vlan.members.includes(h)) ?? null, [segs])

  const base = useMemo(() => {
    const typeOf = Object.fromEntries(data.nodes.map((n) => [n.id, n.type]))
    const tree = orientLinks(data)
    const links = [...tree, ...data.links.filter((l) => l.kind === 'control')]
    const segId = (h) => segmentOf(h)?.vlan.vlanId ?? null
    const rank = (id) => (typeOf[id] === 'host' ? 1 : 0)
    const childOrder = (a, b) => rank(a) - rank(b) || (segId(a) ?? Infinity) - (segId(b) ?? Infinity) || hostSort(a, b)
    const auto = autoPositions(data, { tree, backbone: backboneLinks(tree), links, childOrder })
    const groups = siteGroups(data)
    return { typeOf, tree, links, auto, groups, campus: groups.length > 1 }
  }, [data, segmentOf])
  const pos = useMemo(() => {
    const p = mergePositions(base.auto, layout.positions, base.tree)
    if (!scoped) return p
    const shared = data.nodes.filter((n) => n.wan || n.internet || n.type === 'controller')
    const own = data.nodes.filter((n) => !shared.includes(n) && p[n.id])
    if (!shared.length || !own.length) return p
    const xs = own.map((n) => p[n.id].x)
    const top = Math.min(...own.map((n) => p[n.id].y)) - NODE_H - 120
    const step = NODE_W + 60
    const left = (Math.min(...xs) + Math.max(...xs) + NODE_W) / 2 - (shared.length * step - 60) / 2
    const out = { ...p }
    shared.forEach((n, i) => { out[n.id] = { x: left + i * step, y: top } })
    return out
  }, [base, layout.positions, scoped, data.nodes])
  const frames = useMemo(() => {
    const f = fitCampusFrames(addMissingCampusFrames(layout.frames, base.groups, pos, names), base.groups, pos)
    return scoped ? f.filter((x) => x.group && base.groups.some((g) => g.key === x.group)) : f
  }, [layout.frames, base.groups, pos, scoped, names])

  const patchItem = useCallback((nodeId, patch) => {
    const kind = nodeId.startsWith(FRAME_PREFIX) ? 'frames' : 'notes'
    const id = nodeId.slice((kind === 'frames' ? FRAME_PREFIX : NOTE_PREFIX).length)
    setDraft((d) => d && { ...d, [kind]: d[kind].map((x) => (x.id === id ? { ...x, ...patch } : x)) })
  }, [setDraft])
  const onResize = useCallback((nodeId, p) => patchItem(nodeId, { x: p.x, y: p.y, w: p.width, h: p.height, loose: undefined }), [patchItem])
  const onMoved = useCallback((moved) => {
    setDraft((d) => {
      if (!d) return d
      const next = { ...d, positions: { ...d.positions } }
      for (const { id, position: { x, y } } of moved) {
        if (id.startsWith(FRAME_PREFIX)) next.frames = next.frames.map((f) => (FRAME_PREFIX + f.id === id ? { ...f, x, y, loose: undefined } : f))
        else if (id.startsWith(NOTE_PREFIX)) next.notes = next.notes.map((f) => (NOTE_PREFIX + f.id === id ? { ...f, x, y } : f))
        else next.positions[id] = [x, y]
      }
      return next
    })
  }, [setDraft])
  const start = () => setDraft(structuredClone({ ...savedLayout, frames: addMissingCampusFrames(savedLayout.frames, base.groups, pos, names) }))
  const cancel = () => {
    setDraft(null)
    setPicked(null)
  }
  const add = (kind, c) => {
    const id = newId(kind)
    if (kind === 'frame') {
      setDraft((d) => ({ ...d, frames: [...d.frames, { id, x: c.x - 240, y: c.y - 150, w: 480, h: 300, title: 'Khung mới', loose: true, color: FRAME_COLORS[d.frames.length % FRAME_COLORS.length] }] }))
      setPicked(FRAME_PREFIX + id)
    } else {
      setDraft((d) => ({ ...d, notes: [...d.notes, { id, x: c.x - 110, y: c.y - 40, w: 220, h: 80, text: '', color: '#d97706' }] }))
      setPicked(NOTE_PREFIX + id)
    }
  }
  const campus = () => setDraft((d) => ({ ...d, frames: campusFrames(data, pos, names, d.frames) }))
  const autoArrange = () => {
    setDraft((d) => ({ ...d, positions: {}, frames: d.frames.some((f) => f.group) ? campusFrames(data, base.auto, names, d.frames) : d.frames }))
    setFitSignal((k) => k + 1)
  }
  const save = async () => {
    const positions = Object.keys(draft.positions).length
      ? { ...draft.positions, ...Object.fromEntries(data.nodes.filter((n) => pos[n.id]).map((n) => [n.id, [Math.round(pos[n.id].x), Math.round(pos[n.id].y)]])) }
      : {}
    const round = (x) => ({ ...x, x: Math.round(x.x), y: Math.round(x.y), w: Math.round(x.w), h: Math.round(x.h) })
    setBusy(true)
    try {
      const r = await saveLayout(networkKey, { positions, frames: frames.map((f) => round({ ...f, fitted: undefined })), notes: draft.notes.map(round) })
      setSaved({ key: networkKey, layout: normalizeLayout(r.layout), ok: true })
      setDraft(null)
      setPicked(null)
      toast('Đã lưu bố cục sơ đồ')
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }
  const dirty = editing && JSON.stringify(draft) !== JSON.stringify(savedLayout)

  const graph = useMemo(
    () => buildGraph(data, { names, offline, segmentOf, selected, ...base, pos, layout: { ...layout, frames, notes: scoped ? [] : layout.notes }, editing, onResize, flow }),
    [data, names, offline, segmentOf, selected, base, pos, layout, frames, editing, onResize, scoped, flow],
  )

  const hostIds = new Set(data.nodes.filter((n) => n.type === 'host').map((n) => n.id))
  const shown = segs.filter((x) => x.vlan.members.some((h) => hostIds.has(h)))
  const node = selected && data.nodes.find((n) => n.id === selected)
  const icons = new Set(data.nodes.map((n) => iconOf(n, names)))
  const ctlLinks = data.links.filter((l) => l.kind === 'control')
  const control = { sdn: ctlLinks.some((l) => !l.sdwan), sdwan: ctlLinks.some((l) => l.sdwan) }
  const pickedKind = picked?.startsWith(FRAME_PREFIX) ? 'frame' : picked?.startsWith(NOTE_PREFIX) ? 'note' : null
  const pickedItem = editing && pickedKind && (pickedKind === 'frame' ? layout.frames : layout.notes).find((x) => (pickedKind === 'frame' ? FRAME_PREFIX : NOTE_PREFIX) + x.id === picked)

  return (
    <>
      <Legend isLive={isLive} flow={flow} segments={shown} icons={icons} control={control} campuses={campusLegend(frames, base.groups)} wanRtt={data.links.some((l) => l.wan_rtt)} />
      <div className="topo-body">
        <div className="topo-canvas">
          <Flow key={viewKey} graph={graph} editing={editing} fitSignal={fitSignal} onSelect={setSelected} onPick={setPicked} onMoved={onMoved}>
            {canEdit && saved.ok && !scoped && (
              <EditBar editing={editing} dirty={dirty} busy={busy} canCampus={base.campus} onStart={start} onAdd={add} onCampus={campus} onAuto={autoArrange} onCancel={cancel} onSave={save} />
            )}
          </Flow>
        </div>
        {pickedItem ? (
          <ItemEditor
            kind={pickedKind}
            item={pickedItem}
            onChange={(patch) => patchItem(picked, patch)}
            onDelete={() => {
              const kind = pickedKind === 'frame' ? 'frames' : 'notes'
              setDraft((d) => ({ ...d, [kind]: d[kind].filter((x) => x.id !== pickedItem.id) }))
              setPicked(null)
            }}
            onClose={() => setPicked(null)}
          />
        ) : node && (
          <aside className="topo-panel" aria-label={`Chi tiết ${node.id}`}>
            <div className="topo-panel-head">
              <h3>{names.get(node.id)?.title ?? node.id}</h3>
              <button type="button" className="icon-btn" aria-label="Đóng" onClick={() => setSelected(null)}><Icon name="x" size={16} /></button>
            </div>
            {node.type !== 'controller' && networkKey && (
              <div className="card-body" style={{ paddingBottom: 0 }}>
                <Link className="btn btn-ghost btn-sm" to={`/network/devices?network=${encodeURIComponent(networkKey)}&device=${encodeURIComponent(node.id)}`}>
                  <Icon name="config" size={15} /> Mở màn hình thiết bị
                </Link>
              </div>
            )}
            <DeviceInfo node={node} data={data} names={names} vlans={vlans} intents={intents} isLive={isLive} />
          </aside>
        )}
      </div>
    </>
  )
}
