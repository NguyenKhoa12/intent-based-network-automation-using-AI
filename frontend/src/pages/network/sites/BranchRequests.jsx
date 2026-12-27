import { useState } from 'react'
import Icon from '../../../components/ui/Icon'
import { refreshSites } from '../../../api/sites'
import { useCan } from '../../../auth/useCan'
import { BRANCH_STATUS, useBranches } from '../../../data/useBranches'
import { fmtAgo, fmtTime } from '../../../utils/format'
import BranchModal from './BranchModal'
import BranchWizard from './BranchWizard'
import { lanText, wanText } from './branchText'

// Thẻ "Mở chi nhánh mới" của trang Chi nhánh: yêu cầu mở / đóng chi nhánh khi mạng đang chạy, nút mở trình hướng dẫn
export default function BranchRequests({ network, onOpenSite }) {
  const { data, error, reload } = useBranches(network)
  const canWrite = useCan('config.write')
  const canApprove = useCan('config.approve')
  const [adding, setAdding] = useState(false)
  const [viewing, setViewing] = useState(null)
  if (!network) return null
  const items = data?.items ?? []
  const current = viewing && items.find((r) => r.id === viewing)
  const labels = Object.fromEntries((data?.wans ?? []).map((w) => [w.id, w.label]))
  const changed = () => {
    reload()
    refreshSites()
  }
  const pending = data?.counts?.pending ?? 0
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-head">
        <div>
          <h2>Mở chi nhánh mới {pending > 0 && <span className="badge badge-warning">{pending} chờ duyệt</span>}</h2>
          <p>Thêm chi nhánh vào mạng đang chạy mà không dừng mạng: gửi yêu cầu, người có quyền duyệt, hệ thống tự dựng và cấu hình.</p>
        </div>
        {canWrite && data?.running && data.next && (
          <button type="button" className="btn btn-sm" onClick={() => setAdding(true)}>
            <Icon name="plus" size={14} /> Mở chi nhánh mới
          </button>
        )}
      </div>
      {(error || data?.note) && (
        <div className="card-body"><div className="msg msg-warning">{error || data.note}</div></div>
      )}
      {items.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>Mã</th><th>Tên chi nhánh</th><th>Mạng LAN</th><th>Đường WAN</th><th>Trạng thái</th><th>Gửi bởi</th><th>Thời gian</th><th /></tr>
            </thead>
            <tbody>
              {items.map((r) => {
                const [badge, label] = BRANCH_STATUS[r.status] ?? ['', r.status]
                const when = r.removed_at ?? r.decided_at ?? r.created_at
                return (
                  <tr key={r.id}>
                    <td><b>{r.code}</b></td>
                    <td>{r.profile?.name}<div className="muted small">{[r.profile?.city, r.profile?.country ?? r.profile?.region].filter(Boolean).join(' · ')}</div></td>
                    <td className="small">{lanText(r.spec, data.models)}</td>
                    <td className="small">{wanText(r.spec?.wans, labels)}</td>
                    <td><span className={'badge ' + badge}>{label}</span></td>
                    <td className="small">{r.created_by ?? '—'}</td>
                    <td className="small nowrap" title={fmtTime(when * 1000)}>{fmtAgo(when * 1000)}</td>
                    <td>
                      <button type="button" className={'btn btn-sm nowrap' + (r.status === 'pending' && canApprove ? '' : ' btn-ghost')} onClick={() => setViewing(r.id)}>
                        <Icon name="logs" size={16} /> {r.status === 'pending' && canApprove ? 'Xem & duyệt' : 'Xem chi tiết'}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        data && <div className="card-body"><p className="muted small">Chưa có yêu cầu mở chi nhánh nào.{data.next ? ` Chi nhánh mới kế tiếp sẽ có mã ${data.next.code}.` : ''}</p></div>
      )}
      {adding && data && (
        <BranchWizard network={network} opts={data} code={data.next.code} onSaved={changed} onClose={() => setAdding(false)} />
      )}
      {current && (
        <BranchModal network={network} item={current} opts={data} running={data.running} canWrite={canWrite} canApprove={canApprove}
          onOpenSite={(c) => { setViewing(null); onOpenSite(c) }} onChanged={changed} onClose={() => setViewing(null)} />
      )}
    </div>
  )
}
