import { useEffect, useState } from 'react'
import { getTopology } from './networks'
import { liveNodes, useLive } from './useLive'
import { hostSort } from '../utils/lan'

// Tên các nút theo loại, sắp tự nhiên
const names = (nodes, type) => nodes.filter((n) => n.type === type).map((n) => n.id).sort(hostSort)
// Chi nhánh = site của router biên không phải trụ sở (mạng SD-WAN); mạng thường không có router nên rỗng
const branches = (nodes) => [...new Set(nodes.filter((n) => n.type === 'router' && !n.hub && n.site && n.ha !== 'backup').map((n) => n.site))].sort()

// Danh sách host, switch, chi nhánh của mạng (đang chạy hoặc từ file)
export function useNetworkNodes(key, isRunning) {
  const live = useLive()
  const [file, setFile] = useState({ key: null, hosts: [], switches: [], sites: [], nodes: [] })
  const fromFile = !!key && !isRunning && !key.startsWith('builtin:') && key !== 'legacy'

  useEffect(() => {
    if (!fromFile) return
    let alive = true
    getTopology(key)
      .then((d) => alive && setFile({ key, hosts: names(d.nodes, 'host'), switches: names(d.nodes, 'switch'), sites: branches(d.nodes), nodes: d.nodes }))
      .catch(() => alive && setFile({ key, hosts: [], switches: [], sites: [], nodes: [] }))
    return () => {
      alive = false
    }
  }, [key, fromFile])

  if (isRunning) {
    const nodes = liveNodes(live)
    return { hosts: names(nodes, 'host'), switches: names(nodes, 'switch'), sites: branches(nodes), nodes, live: true }
  }
  if (fromFile && file.key === key) return { hosts: file.hosts, switches: file.switches, sites: file.sites, nodes: file.nodes, live: false }
  return { hosts: [], switches: [], sites: [], nodes: [], live: false }
}
