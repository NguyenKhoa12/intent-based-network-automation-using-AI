import { useState } from 'react'
import { Link } from 'react-router-dom'
import TablePage from '../../../components/ui/TablePage'
import Icon from '../../../components/ui/Icon'
import NetworkGate from '../../../components/network/NetworkGate'
import { useCan } from '../../../auth/useCan'
import { useNetworkView } from '../../../data/useNetworkView'
import { ONBOARD_STATUS, useOnboarding } from '../../../data/useOnboarding'
import { fmtAgo, fmtTime } from '../../../utils/format'
import PlanModal from './PlanModal'
import ReviewModal from './ReviewModal'

const SEEN_BY = { true: 'ONOS (switch SDN)', false: 'LLDP của switch cha' }

// Ô "Thiết bị": tên đặt khi duyệt / khai báo, hoặc mẫu thiết bị khi chưa có tên
function DeviceCell({ r }) {
  return (
    <div>
      <b>{r.label || r.name || 'Chưa đặt tên'}</b>
      <div className="muted small">{r.name ? <span className="mono">{r.name}</span> : r.model ?? '—'}</div>
    </div>
  )
}

// Ô "Vị trí cắm": cổng thật của switch cha, hoặc switch cha dự kiến với dòng khai báo trước
function WhereCell({ r }) {
  if (r.status === 'planned') {
    return <span className="small">Sẽ cắm vào <b>{r.plan_parent}</b>{r.vlan && <div className="muted">Máy phía sau: VLAN {r.vlan}</div>}</span>
  }
  if (!r.parent) return <span className="muted">—</span>
  return (
    <span className="small">
      <span className="mono">{r.port}</span> của <b>{r.parent}</b>
      {r.hosts.length > 0 && <div className="muted">{r.hosts.length} máy phía sau{r.status === 'active' && r.vlan ? ` · VLAN ${r.vlan}` : ''}</div>}
    </span>
  )
}

// Trang Hạ tầng › Tiếp nhận thiết bị: duyệt thiết bị mới cắm vào mạng, khai báo trước để tự cấu hình (ZTP)
export default function OnboardingPage() {
  const v = useNetworkView()
  const { data, error, reload } = useOnboarding(v.ready && v.isRunning ? v.key : null)
  const canWrite = useCan('config.write')
  const canApprove = useCan('config.approve')
  const [status, setStatus] = useState('')
  const [planning, setPlanning] = useState(false)
  const [viewing, setViewing] = useState(null)
  const [busy, setBusy] = useState(false)
  if (!v.ready) return <NetworkGate view={v} />

  const inScope = v.scope.inScope
  const items = (data?.items ?? []).filter((r) => !v.scope.codes || inScope(r.site))
  const parents = (data?.parents ?? []).filter((p) => !v.scope.codes || inScope(p.site))
  const count = (s) => items.filter((r) => r.status === s).length
  const shown = items.filter((r) => !status || r.status === status)
  const current = viewing && items.find((r) => r.id === viewing)
  const rescan = async () => {
    setBusy(true)
    await reload(true)
    setBusy(false)
  }

  const rows = shown.map((r) => {
    const [badge, label] = ONBOARD_STATUS[r.status] ?? ['', r.status]
    const when = r.status === 'planned' ? r.created_at : r.decided_at && r.status !== 'pending' ? r.decided_at : r.seen_at ?? r.created_at
    return [
      <span key="s" className="mono">{r.serial}</span>,
      <span key="st">
        <span className={'badge ' + badge}>{label}</span>
        {r.auto && <div className="small muted" title="Serial khớp khai báo trước, cắm đúng switch cha: hệ thống tự cấu hình">Tự cấu hình (ZTP)</div>}
        {r.status === 'pending' && r.note && <div className="small text-warn" style={{ maxWidth: 360 }}>{r.note}</div>}
      </span>,
      <DeviceCell key="d" r={r} />,
      <WhereCell key="w" r={r} />,
      <span key="si" className="small">{r.site ?? <span className="muted">—</span>}</span>,
      <span key="by" className="small">{r.status === 'planned' ? '—' : SEEN_BY[r.sdn]}</span>,
      <span key="t" className="small nowrap" title={fmtTime(when * 1000)}>{fmtAgo(when * 1000)}</span>,
      <button key="a" type="button" className={'btn btn-sm nowrap' + (r.status === 'pending' ? '' : ' btn-ghost')} onClick={() => setViewing(r.id)}>
        <Icon name="logs" size={16} /> {r.status === 'pending' ? 'Xem & duyệt' : 'Xem chi tiết'}
      </button>,
    ]
  })

  const top = (
    <>
      {data && !data.running && (
        <div className="msg msg-warning" style={{ marginBottom: 12 }}>
          {data.note} <Link to="/system/lab">Hệ thống › Mạng mô phỏng</Link>
        </div>
      )}
      <div className="stat-grid">
        {[
          ['Chờ duyệt', count('pending'), 'Đã cắm vào mạng, cổng đang ở VLAN cách ly'],
          ['Khai báo trước', count('planned'), 'Cắm đúng chỗ thì tự cấu hình (ZTP)'],
          ['Đã tiếp nhận', count('active'), 'Có trong sơ đồ, được giám sát và sao lưu'],
          ['Đã từ chối', count('rejected'), 'Cổng phía switch cha đã tắt'],
        ].map(([label, value, hint]) => (
          <div className="card stat-card" key={label}>
            <div>
              <div className="stat-label">{label}</div>
              <div className="stat-value">{data ? value : '—'}</div>
              <div className="muted small">{hint}</div>
            </div>
          </div>
        ))}
      </div>
    </>
  )

  return (
    <>
      <TablePage
        top={top}
        columns={['Serial', 'Trạng thái', 'Thiết bị', 'Vị trí cắm', 'Chi nhánh', 'Phát hiện qua', 'Thời gian', '']}
        rows={rows}
        actionLabel={canWrite && data?.running ? 'Khai báo thiết bị' : undefined}
        onAction={() => setPlanning(true)}
        filters={
          <select className="input" aria-label="Lọc trạng thái" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Mọi trạng thái</option>
            {Object.entries(ONBOARD_STATUS).map(([k, [, label]]) => <option key={k} value={k}>{label}</option>)}
          </select>
        }
        extraActions={
          data?.running && (
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={rescan} title="Hỏi lại ONOS và bảng LLDP của các switch ngay, không chờ vòng dò 30 giây">
              <Icon name="refresh" size={16} /> Dò lại
            </button>
          )
        }
        emptyTitle={error || (data ? (status ? 'Không có thiết bị ở trạng thái này' : 'Chưa có thiết bị mới') : 'Đang tải...')}
        emptyHint={data && !status ? 'Thiết bị mới cắm vào mạng sẽ hiện ở đây để duyệt. Khai báo trước serial của thiết bị sắp lắp để hệ thống tự cấu hình khi cắm đúng chỗ.' : undefined}
        note={
          <p>
            Switch mới cắm vào mạng chưa có cấu hình: hệ thống thấy nó qua ONOS (chi nhánh SDN) hoặc qua hàng xóm LLDP của switch cha,
            đưa cổng phía switch cha vào VLAN cách ly {data?.quarantine_vlan ?? 4000} rồi mở cảnh báo chờ duyệt. Duyệt thì hệ thống đặt tên
            theo quy ước, nạp cấu hình, bỏ cách ly, đưa thiết bị vào sơ đồ, giám sát, sao lưu và áp dụng lại intent; từ chối thì tắt cổng.
            Ở nơi có chia VLAN, máy phía sau vào VLAN chọn lúc duyệt (hoặc lúc khai báo) và phải ping được gateway; không được thì thiết bị
            trở lại VLAN cách ly, vẫn chờ duyệt kèm lý do.
            Dò tự động mỗi 30 giây.
            {data?.note && data.running && <span className="text-warn"> {data.note}</span>}
          </p>
        }
      />
      {planning && <PlanModal network={v.key} parents={parents} onSaved={() => reload()} onClose={() => setPlanning(false)} />}
      {current && (
        <ReviewModal network={v.key} item={current} parents={data?.parents ?? []} vlan={data?.quarantine_vlan ?? 4000}
          canWrite={canWrite} canApprove={canApprove} onChanged={() => reload()} onClose={() => setViewing(null)} />
      )}
    </>
  )
}
