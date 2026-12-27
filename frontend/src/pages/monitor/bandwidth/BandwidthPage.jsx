import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import NetworkGate from '../../../components/network/NetworkGate'
import EmptyState from '../../../components/ui/EmptyState'
import Tabs from '../../../components/ui/Tabs'
import { getBandwidth } from '../../../api/nms'
import { useNetworkView } from '../../../data/useNetworkView'
import HostRates from './HostRates'
import LinkRates from './LinkRates'
import QueueRates from './QueueRates'
import { useQueues, useRateHistory } from './useRates'

const TABS = [['hosts', 'Từng máy'], ['queues', 'Hàng đợi ưu tiên'], ['links', 'Đường truyền']]
const RANGES = [[0, 'Trực tiếp'], [60, '1 giờ'], [360, '6 giờ'], [1440, '24 giờ']]

// Giám sát › Băng thông: tốc độ từng máy, hàng đợi ưu tiên và mức dùng của đường WAN, đường lên switch
function BandwidthView({ v }) {
  const [params, setParams] = useSearchParams()
  const [minutes, setMinutes] = useState(0)
  const [stats, setStats] = useState(null)
  const [error, setError] = useState('')
  const wanted = params.get('tab')
  const tab = TABS.some(([k]) => k === wanted) ? wanted : 'hosts'
  const span = minutes || 60
  const history = useRateHistory(v.liveData)
  const queues = useQueues(v.key, v.isRunning && tab !== 'hosts')

  useEffect(() => {
    if (!v.isRunning) return undefined
    let alive = true
    const load = () => getBandwidth(v.key, span).then((d) => { if (alive) { setStats(d); setError('') } }, (e) => alive && setError(e.message))
    load()
    const t = setInterval(load, 30000)
    return () => { alive = false; clearInterval(t) }
  }, [v.key, v.isRunning, span])

  const go = (next) => setParams((p) => { const q = new URLSearchParams(p); Object.entries(next).forEach(([k, x]) => q.set(k, x)); return q }, { replace: true })
  if (!v.isRunning) return <div className="page"><EmptyState title="Mạng này chưa chạy" hint="Băng thông chỉ đo được khi mạng đang chạy." /></div>
  if (!v.liveData) return <div className="page"><EmptyState title="Đang tải..." /></div>
  const ranges = tab === 'links' ? RANGES.filter(([m]) => m) : RANGES
  const shownRange = tab === 'links' ? span : minutes
  const spanText = RANGES.find(([m]) => m === span)[1]
  return (
    <div className="page">
      <Tabs tabs={TABS} active={tab} onChange={(k) => go({ tab: k })} />
      <div className="rate-range">
        {tab !== 'queues' && (
          <div className="chips" role="group" aria-label="Khoảng thời gian">
            {ranges.map(([m, label]) => <button type="button" key={m} className={'chip' + (shownRange === m ? ' on' : '')} aria-pressed={shownRange === m} onClick={() => setMinutes(m)}>{label}</button>)}
          </div>
        )}
      </div>
      {error && <div className="msg msg-error" style={{ marginBottom: 12 }}>{error}</div>}
      {tab === 'hosts' && <HostRates v={v} minutes={minutes} stats={stats} spanText={spanText} history={history} picked={params.get('host')} onPick={(h) => go({ host: h })} />}
      {tab === 'queues' && <QueueRates v={v} queues={queues} />}
      {tab === 'links' && <LinkRates v={v} stats={stats} spanText={spanText} ports={queues.now?.ports ?? []} maxMbps={queues.now?.max_mbps} />}
    </div>
  )
}

// Trang Băng thông
export default function BandwidthPage() {
  const v = useNetworkView()
  if (!v.ready) return <NetworkGate view={v} />
  return <BandwidthView key={v.key} v={v} />
}
