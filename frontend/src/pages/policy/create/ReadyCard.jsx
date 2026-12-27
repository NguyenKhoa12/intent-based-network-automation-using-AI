import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ConfirmList, NluDetails, ReviewBlock } from '../../../components/intent/IntentAi'
import { IntentResultBody, VerifyTable } from '../../../components/intent/IntentResult'
import CodeBlock from '../../../components/ui/CodeBlock'
import TypePill from '../../../components/ui/TypePill'
import { netLink } from '../../../config/site'
import { savedState } from './chatText'
import ReasonBox, { OutsideNote } from './ReasonBox'
import StaleNote from './StaleNote'

const WORKING = { apply: 'Đang lưu, áp dụng và kiểm chứng...', recheck: 'Đang xem trước lại theo mạng hiện tại...', cancel: 'Đang hủy...' }

// Bộ hiểu câu đã đọc câu này thế nào
function Understanding({ nlu }) {
  if (!nlu) return null
  return (
    <dl className="kv">
      <dt>Bộ hiểu câu</dt>
      <dd>
        {nlu.label}
        {nlu.parser === 'ml' && nlu.confidence != null && ` · độ tin cậy ${Math.round(nlu.confidence * 100)}%`}
        {nlu.note && <span className="small muted"> ({nlu.note})</span>}
      </dd>
      <NluDetails nlu={nlu} />
    </dl>
  )
}

// Kết quả sau khi bấm Áp dụng: trạng thái, chi tiết áp dụng và kiểm chứng
function Outcome({ result, netParam }) {
  const s = savedState(result)
  const bad = s.badge === 'badge-danger'
  return (
    <div className="mt">
      <span className={'badge ' + s.badge}>{s.label}</span> <span className="small">{s.note}</span>{' '}
      <Link className="small" to={netLink(result.pending ? '/changes/requests' : '/policy/intents', netParam)}>{result.pending ? 'Mở yêu cầu thay đổi' : 'Mở danh sách intent'}</Link>
      {!result.pending && (
        <details className="chat-details" open={bad || undefined}>
          <summary className="small">Kết quả áp dụng và kiểm chứng</summary>
          <IntentResultBody result={result} />
        </details>
      )}
    </div>
  )
}

// Thẻ intent đã hiểu xong: tóm tắt, điểm cần xác nhận, lệnh sẽ chạy, nút áp dụng / chỉ lưu / hủy
export default function ReadyCard({ m, busy, canWrite, netParam, onAct }) {
  const p = m.preview
  const st = m.state ?? {}
  const working = busy?.message === m.id ? busy.what : null
  const open = !st.done && !st.cancelled
  const confirm = st.confirm ?? p.confirm
  const [agreed, setAgreed] = useState(false)
  const [reason, setReason] = useState('')
  const blocked = !!busy || (confirm?.length > 0 && !agreed)
  const label = p.approval ? 'Gửi duyệt và áp dụng' : p.op === 'delete' ? 'Xóa và áp dụng' : 'Áp dụng'
  return (
    <div className="chat-card">
      <div className="chat-card-head"><b>{p.summary}</b> <TypePill type={p.type} params={p.params} />{m.edit_id && <span className="badge">Sửa intent #{m.edit_id}</span>}</div>
      <div className="small muted">Câu intent: {p.text}</div>
      {open && !m.stale && (
        <div className="mt">{st.confirm ? <ConfirmList items={confirm} confirmed={agreed} setConfirmed={setAgreed} disabled={!!busy} /> : <ReviewBlock preview={p} confirmed={agreed} setConfirmed={setAgreed} />}</div>
      )}
      {open && p.warnings.map((w) => <div key={w} className="msg msg-warning">{w}</div>)}
      <details className="chat-details">
        <summary className="small">Lệnh sẽ chạy, phép kiểm chứng và cách hệ thống hiểu câu</summary>
        <Understanding nlu={p.nlu} />
        {p.commands?.length > 0 && <CodeBlock lines={p.commands} />}
        {p.checks?.length > 0 && <VerifyTable checks={p.checks} planned />}
      </details>
      {st.error && <div className="msg msg-error mt">{st.error}</div>}
      {open && !m.stale && <OutsideNote text={p.outside} />}
      {st.cancelled && <div className="small muted mt">Đã hủy, chưa thay đổi gì.</div>}
      {st.done && <Outcome result={st.result} netParam={netParam} />}
      {open && canWrite && (working ? <div className="small muted mt" role="status">{WORKING[working]}</div> : m.stale ? (
        <StaleNote m={m} disabled={!!busy} onAct={onAct} />
      ) : (
        <>
          {p.approval && <ReasonBox id={m.id} value={reason} onChange={setReason} disabled={!!busy} />}
          <div className="page-actions mt">
            <button type="button" className="btn btn-sm" disabled={blocked} onClick={() => onAct(m.id, 'apply', { confirmed: agreed, reason })}>{label}</button>
            <button type="button" className="btn btn-ghost btn-sm" disabled={blocked} onClick={() => onAct(m.id, 'apply', { confirmed: agreed, apply: false, reason })}
              title="Lưu thành phiên bản cấu hình, chưa đưa lên mạng">{p.approval ? 'Gửi duyệt (chỉ lưu)' : 'Chỉ lưu'}</button>
            <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={() => onAct(m.id, 'cancel')}>Hủy</button>
          </div>
        </>
      ))}
      {open && canWrite && p.approval && !p.outside && !m.stale && <p className="small muted mt">Bước phê duyệt đang bật: người có quyền duyệt xong thì hệ thống mới lưu và áp dụng.</p>}
    </div>
  )
}
