import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AiTag, ConfirmList } from '../../../components/intent/IntentAi'
import { IntentResultBody } from '../../../components/intent/IntentResult'
import { netLink } from '../../../config/site'
import { goalState } from './chatText'
import ReasonBox from './ReasonBox'
import StaleNote from './StaleNote'

const WORKING = { goal: 'Đang lưu, áp dụng và kiểm chứng cả bộ...', recheck: 'Đang tính lại phương án theo mạng hiện tại...', cancel: 'Đang hủy...' }

// Một phương án: các intent con, lý do, số máy bị ảnh hưởng
function Option({ o, i, chosen, picked, disabled, onPick }) {
  return (
    <div className="fix-item">
      <div className="fix-body">
        <div className="fix-title">
          {i + 1}. {o.title} <span className="badge">{o.count} máy bị ảnh hưởng</span>{chosen && <span className="badge badge-success">Đã chọn</span>}
        </div>
        <div className="small muted">{o.why}</div>
        <div className="small">Ảnh hưởng: {o.affected}.</div>
        {onPick && o.outside && <div className="small text-warn">{o.outside}</div>}
        {o.notes?.length > 0 && (
          <div className="small mt">
            <b>Cần biết</b>
            <ul className="goal-notes">{o.notes.map((n) => <li key={n}>{n}</li>)}</ul>
          </div>
        )}
        <ol className="chat-steps">
          {o.steps.map((s, k) => (
            <li key={k} className="small">
              {s.id ? `Sửa intent #${s.id}: ${s.text}` : s.text}
              {s.warnings?.length > 0 && (
                <details className="chat-details">
                  <summary>Lưu ý</summary>
                  {s.warnings.map((w) => <div key={w} className="muted">{w}</div>)}
                </details>
              )}
            </li>
          ))}
        </ol>
      </div>
      {onPick && <button type="button" className={'btn btn-sm' + (picked ? '' : ' btn-ghost')} aria-pressed={picked} disabled={disabled} onClick={() => onPick(i)}>{picked ? 'Đang chọn' : 'Chọn'}</button>}
    </div>
  )
}

// Các phương án cho một câu nêu mục tiêu: chọn một, lưu cả bộ intent con thành một phiên bản
export default function GoalCard({ m, busy, canWrite, netParam, onAct }) {
  const { options } = m.goal
  const split = m.goal.goal?.goal === 'split'
  const st = m.state ?? {}
  const working = busy?.message === m.id ? busy.what : null
  const open = !st.done && !st.cancelled
  const [picked, setPicked] = useState(null)
  const [agreed, setAgreed] = useState(false)
  const [reason, setReason] = useState('')
  const now = picked ?? (st.confirm ? st.chosen : null)
  const approval = m.goal.approval || (now != null && !!options[now].outside)
  const confirm = now == null ? [] : options[now].steps.flatMap((s, k) => s.confirm.map((t) => ({ kind: 'goal', text: `bước ${k + 1}: ${t}` })))
  const active = open && canWrite && !m.stale && !working
  const pick = (i) => {
    setPicked(i)
    setAgreed(false)
  }
  const result = st.done ? goalState(st.result) : null
  return (
    <div className="chat-card">
      <div className="chat-card-head"><b>{m.goal.sentence}</b> {!split && <AiTag code="CD04" />}</div>
      <div className="small muted">{!split && 'Máy, đường đi và ngưỡng lấy từ mô hình mạng và số đo, không phải do LLM nghĩ ra. '}Cả bộ lưu thành một phiên bản; một intent con không đạt thì quay lui cả bộ.</div>
      {options.map((o, i) => (
        <Option key={o.title} o={o} i={i} chosen={st.done && st.chosen === i} picked={now === i} disabled={!!busy} onPick={active ? pick : null} />
      ))}
      {st.error && <div className="msg msg-error mt">{st.error}</div>}
      {st.cancelled && <div className="small muted mt">Đã hủy, chưa thay đổi gì.</div>}
      {result && (
        <div className="mt">
          <span className={'badge ' + result.badge}>{result.label}</span> <span className="small">{result.note}</span>{' '}
          <Link className="small" to={netLink(st.result.pending ? '/changes/requests' : '/policy/intents', netParam)}>{st.result.pending ? 'Mở yêu cầu thay đổi' : 'Mở danh sách intent'}</Link>
          {!st.result.pending && (
            <details className="chat-details" open={result.badge === 'badge-danger' || undefined}>
              <summary className="small">Kết quả áp dụng và kiểm chứng</summary>
              <IntentResultBody result={st.result} />
            </details>
          )}
        </div>
      )}
      {open && canWrite && (working ? <div className="small muted mt" role="status">{WORKING[working]}</div> : m.stale ? (
        <StaleNote m={m} disabled={!!busy} onAct={onAct} />
      ) : (
        <>
          <ConfirmList items={confirm} confirmed={agreed} setConfirmed={setAgreed} disabled={!!busy} />
          {approval && now != null && <ReasonBox id={m.id} value={reason} onChange={setReason} disabled={!!busy} />}
          <div className="page-actions mt">
            <button type="button" className="btn btn-sm" disabled={!!busy || now == null || (confirm.length > 0 && !agreed)}
              onClick={() => onAct(m.id, 'goal', { option: now, confirmed: agreed, reason })}>
              {now == null ? 'Chọn một phương án ở trên' : approval ? `Gửi duyệt phương án ${now + 1}` : `Áp dụng phương án ${now + 1}`}
            </button>
            <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={() => onAct(m.id, 'cancel')}>Hủy</button>
          </div>
        </>
      ))}
      {open && canWrite && approval && !m.stale && <p className="small muted mt">Bước phê duyệt đang bật: cả bộ intent con được gửi trong một yêu cầu.</p>}
    </div>
  )
}
