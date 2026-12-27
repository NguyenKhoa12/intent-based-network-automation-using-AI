import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AiTag, ConfirmList, FallbackNote } from '../../../components/intent/IntentAi'
import { netLink } from '../../../config/site'
import ReasonBox from './ReasonBox'
import StaleNote from './StaleNote'

// Kết quả tạo một bước của kế hoạch
function StepResult({ r }) {
  if (!r) return null
  if (!r.ok) return <div className="small text-danger">{r.msg}</div>
  return <div className="small text-ok">{r.request ? `Đã gửi yêu cầu phê duyệt #${r.request}` : `Đã tạo intent #${r.id}, phiên bản #${r.revision}`}</div>
}

// Kế hoạch nhiều intent: các bước theo thứ tự, tạo lần lượt trên máy chủ
export default function PlanCard({ m, busy, canWrite, netParam, onAct, onFill, canFill }) {
  const { plan } = m
  const st = m.state ?? {}
  const steps = st.steps ?? {}
  const working = busy?.message === m.id ? busy.what : null
  const open = !st.done && !st.cancelled && !st.replaced
  const [agreed, setAgreed] = useState(false)
  const [reason, setReason] = useState('')
  const todo = plan.steps.filter((s, i) => !s.error && !s.missing && !s.errors?.length && !steps[i]?.ok)
  const left = todo.length
  const approval = plan.approval || todo.some((s) => s.outside)
  const made = plan.steps.filter((_, i) => steps[i]?.ok).length
  const confirm = st.confirm ?? plan.confirm
  return (
    <div className="chat-card">
      <div className="chat-card-head"><b>Kế hoạch {plan.total} intent</b> <AiTag code="CD01" /></div>
      <div className="small muted">{plan.by}; mỗi bước là một intent riêng, được kiểm tra, phê duyệt và kiểm chứng riêng.</div>
      {!left && !made && <FallbackNote nlu={plan} />}
      <ol className="chat-steps">
        {plan.steps.map((s, i) => (
          <li key={i}>
            <div className="fix-title">{s.error ? 'Không hiểu' : s.summary || s.type_label}</div>
            {s.text && <div className="small">Câu: {s.text}</div>}
            {s.error && <div className="small text-danger">{s.error}</div>}
            {s.missing && <div className="small text-warn">{s.message}</div>}
            {!steps[i]?.ok && s.errors?.map((e) => <div key={e} className="small text-danger">{e}</div>)}
            {!steps[i]?.ok && s.outside && <div className="small text-warn">{s.outside}</div>}
            {!steps[i]?.ok && s.warnings?.map((w) => <div key={w} className="small muted">{w}</div>)}
            <StepResult r={steps[i]} />
            {s.missing && open && canWrite && canFill(s.type) && <button type="button" className="link-btn small" onClick={() => onFill(s)}>Điền bằng biểu mẫu</button>}
          </li>
        ))}
      </ol>
      {st.error && <div className="msg msg-error mt">{st.error}</div>}
      {st.cancelled && <div className="small muted mt">Đã hủy, chưa tạo bước nào.</div>}
      {st.replaced && <div className="small muted mt">Đã thay bằng kế hoạch mới ở dưới.</div>}
      {made > 0 && <div className="small mt">Đã tạo {made}/{plan.total} bước. <Link to={netLink('/policy/intents', netParam)}>Mở danh sách intent</Link></div>}
      {open && canWrite && left > 0 && (working ? (
        <div className="small muted mt" role="status">{working === 'run' ? 'Đang tạo từng bước, rời trang vẫn chạy tiếp...' : 'Đang kiểm tra lại kế hoạch theo mạng hiện tại...'}</div>
      ) : m.stale ? (
        <StaleNote m={m} disabled={!!busy} onAct={onAct} />
      ) : (
        <>
          <ConfirmList items={confirm} confirmed={agreed} setConfirmed={setAgreed} disabled={!!busy} />
          {approval && <ReasonBox id={m.id} value={reason} onChange={setReason} disabled={!!busy} />}
          <div className="page-actions mt">
            <button type="button" className="btn btn-sm" disabled={!!busy || (confirm?.length > 0 && !agreed)} onClick={() => onAct(m.id, 'run', { confirmed: agreed, reason })}>{approval ? `Gửi lần lượt ${left} bước hợp lệ` : `Tạo lần lượt ${left} bước hợp lệ`}</button>
            {!made && <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={() => onAct(m.id, 'cancel')}>Hủy</button>}
          </div>
        </>
      ))}
    </div>
  )
}
