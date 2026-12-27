import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useControlStatus } from '../api/control'
import { useIntents } from '../api/intents'
import { getTopology, listNetworks } from '../api/networks'
import { useLive } from '../api/useLive'
import { useCan } from '../auth/useCan'
import { deviceNames } from '../utils/devices'
import { useScope } from './scope'

// Dữ liệu một mạng cho các trang: sơ đồ, trạng thái chạy, phạm vi, quyền
export function useNetworkView() {
  const [params, setParams] = useSearchParams()
  const wanted = params.get('network')
  const data = useIntents(wanted === 'live' ? '' : wanted || '')
  const key = data?.network_key
  const isRunning = !!data?.is_running
  const live = useLive()
  const [ctl, refreshCtl] = useControlStatus()
  const canControl = useCan('network.control')
  const canWrite = useCan('config.write')
  const scope = useScope()
  const device = params.get('device')
  const openDevice = (id) =>
    setParams((p) => {
      const next = new URLSearchParams(p)
      if (id) next.set('device', id)
      else next.delete('device')
      return next
    })
  const [files, setFiles] = useState(null)
  const [fileTopo, setFileTopo] = useState(null)

  useEffect(() => {
    let alive = true
    listNetworks()
      .then((d) => alive && setFiles(d))
      .catch(() => alive && setFiles({ networks: [], skipped: [] }))
    return () => {
      alive = false
    }
  }, [])

  const file = files?.networks.find((n) => n.id === key)
  const fromFile = !!file && !file.error && !isRunning
  useEffect(() => {
    if (!fromFile) return
    let alive = true
    getTopology(key)
      .then((d) => alive && setFileTopo({ key, data: d }))
      .catch(() => alive && setFileTopo({ key, data: null }))
    return () => {
      alive = false
    }
  }, [key, fromFile])

  const vlans = useMemo(() => data?.vlans ?? [], [data])
  const liveData = isRunning && live?.running ? live : null
  const viewData = liveData ?? (fromFile && fileTopo?.key === key ? fileTopo.data : null)
  const names = useMemo(() => deviceNames(viewData, vlans), [viewData, vlans])
  const fromWeb = ctl?.available === true && ctl.running

  return {
    ready: !!data && !!key,
    data,
    key,
    isRunning,
    live,
    liveData,
    viewData,
    ctl,
    refreshCtl,
    canControl,
    canWrite,
    scope,
    device,
    openDevice,
    files,
    file,
    vlans,
    intents: data?.intents ?? [],
    names,
    net: data?.networks?.find((n) => n.key === key),
    fromWeb,
    onosFallback: isRunning && fromWeb && ctl.network_id === key && ctl.fallback ? ctl.fallback : null,
    manage: canControl && !scope.managed,
    netParam: wanted && wanted !== 'live' ? key : null,
    nodeIn: scope.codes ? scope.nodeIn : null,
    nodeSites: scope.nodeSites,
  }
}
