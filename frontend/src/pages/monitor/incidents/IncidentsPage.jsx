import { useCallback, useEffect, useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import { getIncidents } from '../../../api/ai'
import { ALERT_SEVERITY } from '../../../api/nms'
import { useNetworkKey } from '../../../api/intents'
import IncidentModal from './IncidentModal'
import { incidentState, incidentWhen } from './status'

const RANGES = [[24, '24 giờ'], [168, '7 ngày'], [720, '30 ngày']]

// Trang Sự cố
export default function IncidentsPage() {
  const network = useNetworkKey()
  const [hours, setHours] = useState(168)
  const [res, setRes] = useState(null)
  const [error, setError] = useState('')
  const [viewing, setViewing] = useState(null)
  const [now, setNow] = useState(() => Date.now() / 1000)

  const load = useCallback(() => {
    if (!network) return
    getIncidents(network, hours).then((d) => { setRes(d); setNow(Date.now() / 1000); setError('') }, (e) => setError(e.message))
  }, [network, hours])
  useEffect(() => {
    load()
    const t = setInterval(load, 30000)
    return () => clearInterval(t)
  }, [load])

  return (
    <div className="page">
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Sự cố đã gom <span className="ai-tag">BL05</span></h2>
            <p>Cảnh báo xảy ra gần nhau về thời gian và vị trí được gom thành một sự cố; bấm vào một sự cố để xem cảnh báo gốc và diễn biến từng cảnh báo</p>
          </div>
          <div className="chips">
            {RANGES.map(([h, l]) => <button type="button" key={h} className={'chip' + (hours === h ? ' on' : '')} onClick={() => setHours(h)}>{l}</button>)}
          </div>
        </div>
        {res && (
          <div className="list-meta">
            {res.alerts} cảnh báo → {res.count} sự cố{res.compression ? ` (gọn ${res.compression} lần)` : ''} · gom trong cửa sổ {res.window} giây
          </div>
        )}
        {error && <div className="card-body"><div className="msg msg-error">{error}</div></div>}
        {res && !res.incidents.length && <EmptyState title="Không có sự cố" hint="Cảnh báo của backend (lệch cấu hình, SD-WAN, sức khỏe, bất thường...) và của website được gom ở đây." />}
        {res?.incidents?.length > 0 && (
          <div className="incident-list">
            {res.incidents.map((i) => {
              const when = incidentWhen(i, now)
              return (
                <div key={i.id} className="incident-item" role="button" tabIndex={0} aria-label={`Xem chi tiết sự cố ${i.id}`}
                  onClick={() => setViewing(i)} onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), setViewing(i))}>
                  <div className="fix-head">
                    <span className="mono incident-id">#{i.id}</span>
                    <span className={'badge ' + incidentState(i).badge}>{incidentState(i).label}</span>
                    <span className={'badge ' + (ALERT_SEVERITY[i.root.severity]?.badge ?? '')}>{i.root.kind_label}</span>
                    <span className="incident-when">
                      <span>{when.range}</span>
                      <span className="incident-span">{when.span}</span>
                    </span>
                    <span className="incident-more small">Chi tiết <Icon name="chevronRight" size={14} /></span>
                  </div>
                  <div className="incident-text">{i.root.message}</div>
                  <div className="cell-sub wrap">
                    {i.size} cảnh báo{i.children.length > 0 ? ` (${i.children.length} hệ quả)` : ''} · {Object.entries(i.kinds).map(([k, n]) => `${k} ×${n}`).join(', ')}
                    {i.devices.length > 0 && <> · thiết bị: <span className="mono">{i.devices.join(', ')}</span></>}
                  </div>
                </div>
              )
            })}
          </div>
        )}
        {res?.rules?.length > 0 && (
          <details className="list-foot small">
            <summary>Luật kết hợp học từ lịch sử (cảnh báo nào hay kéo theo cảnh báo nào)</summary>
            <ul style={{ paddingLeft: 18 }}>{res.rules.map((r) => <li key={r.if + r.then}>{r.if} → {r.then}: {Math.round(r.p * 100)}%</li>)}</ul>
          </details>
        )}
      </div>
      {viewing && <IncidentModal incident={viewing} onClose={() => setViewing(null)} />}
    </div>
  )
}
