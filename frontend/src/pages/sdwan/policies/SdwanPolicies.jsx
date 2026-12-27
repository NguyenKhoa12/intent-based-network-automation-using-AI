import { useState } from 'react'
import { Link } from 'react-router-dom'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { COMPLIANCE, deleteIntent, INTENT_STATUS, pendingNote, refreshIntents, updateIntent } from '../../../api/intents'
import { linkLabel } from '../../../utils/sdwan'
import { PathCell, Table } from '../SdwanTable'
import PolicyCreator from './PolicyCreator'

// Danh sách chính sách SD-WAN
export default function SdwanPolicies({ data, networkKey, policies, canWrite }) {
  const [deleting, setDeleting] = useState(null)
  const branches = data.sites.filter((s) => !s.hub)

  const togglePolicy = async (p) => {
    try {
      const r = await updateIntent(p.id, networkKey, { enabled: !p.enabled })
      toast(pendingNote(r) ?? (p.enabled ? `Đã tắt intent #${p.id}` : `Đã bật intent #${p.id}`))
    } catch (e) {
      toast(e.message, 'error')
    }
    refreshIntents()
  }

  return (
    <>
      <div className="card">
        <div className="card-head">
          <div><h2>Chính sách chọn đường theo ứng dụng</h2><p>Đi đường ưu tiên (hoặc chia tải trên nhóm đường) khi đạt SLA; không đạt thì rút đường đó ra / chuyển sang đường dự phòng, ổn định lại thì quay về. Áp cho chi nhánh với trụ sở hoặc đi thẳng giữa hai chi nhánh.</p></div>
          <Link to={`/policy/intents?network=${encodeURIComponent(networkKey)}`} className="small">Mọi intent →</Link>{' '}
          <Link to={`/changes/versions?network=${encodeURIComponent(networkKey)}`} className="small">Phiên bản cấu hình →</Link>
        </div>
        <Table columns={['#', 'Chính sách', 'Đường đang dùng', 'Trạng thái', 'Tuân thủ', 'Bật', '']} empty="Chưa có chính sách SD-WAN">
          {policies.map((p) => {
            const st = INTENT_STATUS[p.status]
            const c = p.compliance ? COMPLIANCE[p.compliance.state] ?? COMPLIANCE.unknown : null
            return (
              <tr key={p.id}>
                <td className="mono">{p.id}</td>
                <td>{p.summary}<div className="muted small">{p.text}</div></td>
                <td>{(p.paths ?? []).map((x) => <div key={x.site} className="nowrap">{x.label ?? linkLabel(x.site, data.hub)}: <PathCell path={x} /></div>)}{!p.paths?.length && <span className="muted">—</span>}</td>
                <td><span className={'badge nowrap ' + st.badge} title={p.message ?? ''}>{st.label}</span></td>
                <td>{c ? <span className={'badge nowrap ' + c.badge} title={p.compliance.reasons.join('\n')}>{c.label}</span> : <span className="muted">—</span>}</td>
                <td>
                  <button type="button" role="switch" aria-checked={p.enabled} aria-label={`Bật/tắt intent #${p.id}`} className={'switch sm' + (p.enabled ? ' on' : '')} disabled={!canWrite} onClick={() => togglePolicy(p)}>
                    <span className="switch-thumb" />
                  </button>
                </td>
                <td>
                  <div className="row-actions">
                    <button type="button" className="icon-btn danger" title="Xóa" aria-label="Xóa" disabled={!canWrite} onClick={() => setDeleting(p)}><Icon name="trash" size={16} /></button>
                  </div>
                </td>
              </tr>
            )
          })}
        </Table>
      </div>
      {canWrite && <PolicyCreator networkKey={networkKey} sites={branches.map((s) => s.site)} allSites={data.sites.map((s) => s.site)} hub={data.hub} apps={data.apps} />}
      {deleting && (
        <ConfirmModal
          message={`Xóa intent #${deleting.id} (${deleting.summary})? Luật chọn đường của nó được gỡ khỏi router; lưu lượng quay về định tuyến nền.`}
          onConfirm={async () => {
            try {
              const r = await deleteIntent(deleting.id, networkKey)
              toast(pendingNote(r) ?? `Đã xóa intent #${deleting.id}`)
            } catch (e) {
              toast(e.message, 'error')
            }
            refreshIntents()
          }}
          onClose={() => setDeleting(null)}
        />
      )}
    </>
  )
}
