import { useState } from 'react'
import TablePage from '../../../components/ui/TablePage'
import CodeBlock from '../../../components/ui/CodeBlock'
import Modal from '../../../components/ui/Modal'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Icon from '../../../components/ui/Icon'
import { VerifySummary, VerifyTable } from '../../../components/intent/IntentResult'
import DriftList from '../../../components/intent/DriftList'
import TypePill from '../../../components/ui/TypePill'
import { toast } from '../../../components/ui/toast'
import { COMPLIANCE, deleteIntent, INTENT_STATUS, refreshIntents, updateIntent, verifyIntents } from '../../../api/intents'
import { useScope } from '../../../data/scope'
import { fmtTime } from '../../../utils/format'

// Trạng thái tuân thủ (Assurance) của intent đang áp dụng; di chuột để xem lý do
function ComplianceBadge({ c }) {
  if (!c) return <span className="muted">—</span>
  const st = COMPLIANCE[c.state] ?? COMPLIANCE.unknown
  const tip = c.reasons.length ? c.reasons.join('\n') : c.state === 'unknown' || c.state === 'unverified' ? 'Chưa đối chiếu cấu hình, chưa kiểm chứng' : 'Cấu hình trên switch khớp, kiểm chứng đạt'
  return <span className={'badge nowrap ' + st.badge} title={tip}>{st.label}</span>
}

// Hộp chi tiết một intent: sửa câu, trạng thái, lệnh đã chạy
function IntentDetail({ intent, network, canWrite, onClose, onSaved }) {
  const [text, setText] = useState(intent.text)
  const [busy, setBusy] = useState(false)
  const st = INTENT_STATUS[intent.status]

  const save = async () => {
    setBusy(true)
    try {
      const r = await updateIntent(intent.id, network, { text })
      onSaved({ title: `Đã sửa intent #${intent.id}`, ...r })
      onClose()
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }

  return (
    <Modal title={`Intent #${intent.id}`} onClose={onClose} wide>
      <div className="modal-body">
        <dl className="kv">
          <dt>Hiểu là</dt><dd><b>{intent.summary}</b> <TypePill type={intent.type} params={intent.params} /></dd>
          <dt>Trạng thái</dt>
          <dd>
            <span className={'badge ' + st.badge}>{st.label}</span>
            {intent.pending && <span className="small muted" style={{ marginLeft: 8 }}>Đã sửa, mạng còn chạy bản trước của intent này</span>}
            {intent.request && <span className="small" style={{ marginLeft: 8, color: 'var(--warning)' }}>Có yêu cầu #{intent.request.id} đang chờ duyệt: {intent.request.summary}</span>}
            {intent.message && <span className="small" style={{ marginLeft: 8, color: 'var(--danger)' }}>{intent.message}</span>}
          </dd>
          {intent.compliance && (
            <>
              <dt>Tuân thủ</dt>
              <dd>
                <ComplianceBadge c={intent.compliance} />
                <DriftList items={intent.compliance.drift} />
                {intent.compliance.reasons
                  .filter((r) => !intent.compliance.drift.some((d) => d.text === r))
                  .map((r) => <div key={r} className="small">{r}</div>)}
              </dd>
            </>
          )}
          <dt>Người tạo</dt><dd>{intent.created_by} · {fmtTime(intent.created_at * 1000)}</dd>
          {intent.updated_by && <><dt>Sửa lần cuối</dt><dd>{intent.updated_by} · {fmtTime(intent.updated_at * 1000)}</dd></>}
        </dl>

        <div className="field mt">
          <label htmlFor="edit-text">Câu intent</label>
          <textarea id="edit-text" className="input" rows={2} value={text} onChange={(e) => setText(e.target.value)} disabled={!canWrite} />
        </div>

        <h4 style={{ margin: '4px 0 8px' }}>
          Lệnh cấu hình của intent ({intent.commands.length}) <span className="muted small">— mỗi lần áp dụng chỉ chạy lệnh cho phần đang lệch trên switch</span>
        </h4>
        {intent.commands.length ? <CodeBlock lines={intent.commands} /> : <p className="muted small">Chưa áp dụng lên mạng đang chạy.</p>}

        <h4 style={{ margin: '14px 0 8px' }}>Kiểm chứng gần nhất {intent.verify && <span className="muted small">({fmtTime(intent.verify.time * 1000)})</span>}</h4>
        {intent.verify ? <VerifyTable checks={intent.verify.checks} /> : <p className="muted small">Chưa kiểm chứng.</p>}
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={onClose}>Đóng</button>
        {canWrite && (
          <button type="button" className="btn" disabled={busy || !text.trim() || text.trim() === intent.text} onClick={save}>
            {busy ? 'Đang lưu...' : 'Lưu thay đổi'}
          </button>
        )}
      </div>
    </Modal>
  )
}

// Danh sách intent, lọc theo trạng thái, loại, tuân thủ
export default function IntentList({ top, data, canWrite, canControl, onResult }) {
  const key = data?.network_key
  const [busy, setBusy] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState('')
  const [compFilter, setCompFilter] = useState('')
  const [viewing, setViewing] = useState(null)
  const [deleting, setDeleting] = useState(null)

  const scope = useScope()
  const intents = (data?.intents ?? []).filter((it) => !scope.codes || !it.sites || it.sites.some((c) => scope.codes.has(c)))
  const sitesText = (it) => (it.sites?.length ? it.sites.map((c) => (c === '*' ? 'dùng chung' : c)).join(' · ') : '')

  const run = async (k, fn) => {
    setBusy(k)
    try {
      return await fn()
    } catch (e) {
      toast(e.message, 'error')
      return null
    } finally {
      setBusy('')
      refreshIntents()
    }
  }

  const verifyOne = async (it) => {
    const r = await run(`verify-${it.id}`, () => verifyIntents([it.id]))
    if (r) onResult({ title: `Kiểm chứng intent #${it.id}`, verify: r })
  }

  const toggle = async (it) => {
    const r = await run(`toggle-${it.id}`, () => updateIntent(it.id, key, { enabled: !it.enabled }))
    if (r) onResult({ title: `${it.enabled ? 'Đã tắt' : 'Đã bật'} intent #${it.id}`, ...r })
  }

  const remove = async (it) => {
    const r = await run(`del-${it.id}`, () => deleteIntent(it.id, key))
    if (r) onResult({ title: `Đã xóa intent #${it.id}`, ...r })
  }

  const rows = intents
    .filter((it) => !statusFilter || it.status === statusFilter)
    .filter((it) => !typeFilter || it.type === typeFilter)
    .filter((it) => !compFilter || it.compliance?.state === compFilter)
    .map((it) => {
      const st = INTENT_STATUS[it.status]
      return [
        <b key="id">#{it.id}</b>,
        <div key="t">
          <div>{it.text}</div>
          <div className="muted small">{it.summary}{sitesText(it) && <> · <span title="Chi nhánh intent chạm tới">{sitesText(it)}</span></>}</div>
        </div>,
        <TypePill key="ty" type={it.type} params={it.params} />,
        <span key="s" className="nowrap">
          <span className={'badge ' + st.badge} title={it.pending ? 'Đã sửa nhưng chưa áp dụng: mạng còn chạy bản trước của intent này' : it.message || undefined}>{st.label}</span>
          {it.pending && <div className="muted small">đã sửa, chưa áp dụng</div>}
          {it.request && (
            <div className="small" style={{ color: 'var(--warning)' }} title={`${it.request.username}: ${it.request.summary}`}>
              chờ duyệt {it.request.op === 'delete' ? 'xóa' : 'sửa'} (#{it.request.id})
            </div>
          )}
        </span>,
        <ComplianceBadge key="cp" c={it.compliance} />,
        <VerifySummary key="v" verify={it.verify} />,
        <span key="c" className="small nowrap">{it.created_by}<br /><span className="muted">{fmtTime(it.created_at * 1000)}</span></span>,
        <div key="a" className="row-actions">
          <button type="button" className="icon-btn" title="Chi tiết, sửa" aria-label="Chi tiết" onClick={() => setViewing(it.id)}><Icon name="logs" size={16} /></button>
          <button
            type="button"
            role="switch"
            aria-checked={it.enabled}
            aria-label={it.enabled ? 'Tắt intent' : 'Bật intent'}
            title={it.enabled ? 'Tắt intent' : 'Bật intent'}
            className={'switch sm' + (it.enabled ? ' on' : '')}
            disabled={!canWrite || !!busy}
            onClick={() => toggle(it)}
            style={{ margin: '0 4px' }}
          >
            <span className="switch-thumb" />
          </button>
          <button type="button" className="icon-btn" title="Kiểm chứng bằng ping" aria-label="Kiểm chứng" disabled={!canControl || it.status !== 'applied' || !!busy} onClick={() => verifyOne(it)}><Icon name="check" size={16} /></button>
          <button type="button" className="icon-btn danger" title="Xóa" aria-label="Xóa" disabled={!canWrite || !!busy} onClick={() => setDeleting(it)}><Icon name="trash" size={16} /></button>
        </div>,
      ]
    })

  const viewingIntent = intents.find((i) => i.id === viewing)

  return (
    <>
      <TablePage
        top={top}
        columns={['#', 'Intent', 'Loại', 'Trạng thái', 'Tuân thủ', 'Kiểm chứng', 'Người tạo', '']}
        rows={rows}
        filters={
          <>
            <select className="input" aria-label="Lọc loại" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
              <option value="">Mọi loại</option>
              <option value="lan">Chỉ LAN riêng</option>
              <option value="vlan">Chỉ VLAN</option>
              <option value="block">Chỉ chặn truy cập</option>
              <option value="sdwan">Chỉ SD-WAN</option>
              <option value="qos">Chỉ QoS (băng thông, ưu tiên)</option>
              <option value="route">Chỉ định tuyến giữa LAN / VLAN</option>
              <option value="acl">Chỉ ACL trên router gateway</option>
              <option value="allow">Chỉ cho phép / chặn giữa vùng (tường lửa)</option>
            </select>
            <select className="input" aria-label="Lọc trạng thái" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">Mọi trạng thái</option>
              {Object.entries(INTENT_STATUS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
            </select>
            <select className="input" aria-label="Lọc mức tuân thủ" value={compFilter} onChange={(e) => setCompFilter(e.target.value)}>
              <option value="">Mọi mức tuân thủ</option>
              {Object.entries(COMPLIANCE).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
            </select>
          </>
        }
        emptyTitle={data?.error || (data ? 'Chưa có intent nào' : 'Đang tải...')}
        emptyHint={data && !data.error ? 'Mở trang Tạo intent, ví dụ: Tạo VLAN 120 tên DuAn cho h1, h2' : undefined}
      />
      {viewingIntent && (
        <IntentDetail
          intent={viewingIntent}
          network={key}
          canWrite={canWrite}
          onClose={() => setViewing(null)}
          onSaved={(r) => { onResult(r); refreshIntents() }}
        />
      )}
      {deleting && (
        <ConfirmModal
          title="Xóa intent"
          message={`Xóa intent #${deleting.id} "${deleting.text}"? Cấu hình của intent sẽ được gỡ khỏi switch. Có thể khôi phục ở Quản lý thay đổi › Phiên bản cấu hình.`}
          onConfirm={() => remove(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}
    </>
  )
}
