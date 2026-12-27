import { useState } from 'react'
import Icon from '../../../components/ui/Icon'
import DriftList from '../../../components/intent/DriftList'
import { COMPLIANCE, listVerifyRuns, VERIFY_TRIGGERS } from '../../../api/intents'
import { fmtAgo, fmtTime } from '../../../utils/format'

// Số giây -> chuỗi phút / giây
const minutes = (s) => (s >= 60 ? `${s / 60} phút` : `${s} giây`)

// Phần AI (backend reporting._ai_assurance): KP01 chẩn đoán nguyên nhân khi kiểm chứng không đạt
function AiAssurance({ ai, verifyAlert }) {
  if (!ai) return null
  const dg = verifyAlert ? ai.diagnosis : null
  const dc = ai.drift_cause
  if (!dg && !dc) return null
  return (
    <div className="ai-box">
      {dg && (
        <div>
          <b>Chẩn đoán nguyên nhân</b> <span className="ai-tag">KP01</span> ({dg.how}): {dg.summary}
          {dg.causes?.length > 0 && (
            <ul>
              {dg.causes.slice(0, 3).map((c) => (
                <li key={c.cause}>{c.label} — {Math.round(c.prob * 100)}%{c.component ? ` (${c.component})` : ''}{c.fix ? <span className="muted"> · {c.fix}</span> : ''}</li>
              ))}
            </ul>
          )}
          {dg.suspects?.length > 0 && (
            <div className="small muted">Liên kết nghi ngờ (khoanh vùng theo đường đi của các cặp ping hỏng): {dg.suspects.map((x) => `${x.link.replace('|', '–')}${x.down ? ' (đang mất)' : ''}`).join(', ')}</div>
          )}
        </div>
      )}
      {dc && (
        <div className={dg ? 'mt' : ''}>
          <b>Lần lệch gần nhất</b> <span className="ai-tag">KP02</span> ({fmtAgo(dc.time * 1000)}, {dc.n} điểm): nguyên nhân có thể là <b>{dc.cause_label}</b>
          {dc.confidence != null && ` (${Math.round(dc.confidence * 100)}%)`}
          {dc.switches?.length > 0 && <span className="muted"> · switch {dc.switches.slice(0, 5).join(', ')}</span>}
        </div>
      )}
    </div>
  )
}

// Lịch sử kiểm chứng: tải khi mở
function VerifyHistory({ network }) {
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState('')
  const load = () => listVerifyRuns(network, 20).then((r) => setRuns(r.items), (e) => setError(e.message))
  return (
    <details className="small" onToggle={(e) => e.currentTarget.open && load()}>
      <summary>Lịch sử kiểm chứng (đạt / tổng phép thử)</summary>
      {error && <div className="msg msg-error">{error}</div>}
      {!runs && !error && <p className="muted">Đang tải...</p>}
      {runs && !runs.length && <p className="muted">Chưa có lần kiểm chứng nào.</p>}
      {runs?.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Thời gian</th><th>Nguồn</th><th>Phiên bản</th><th>Kết quả</th><th>ms</th><th>Không đạt</th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="nowrap">{fmtTime(r.time * 1000)}</td>
                  <td>{VERIFY_TRIGGERS[r.trigger] ?? r.trigger}</td>
                  <td>{r.revision_id ? `#${r.revision_id}` : '—'}</td>
                  <td><span className={'badge ' + (!r.total ? '' : r.passed === r.total ? 'badge-success' : 'badge-danger')}>{r.total ? `${r.passed}/${r.total}` : 'Chưa kiểm chứng'}</span></td>
                  <td>{r.duration_ms}</td>
                  <td className="muted">{r.failed.map((f) => f.text).join('; ') || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </details>
  )
}

// Bảng Assurance: trạng thái tuân thủ, lần kiểm chứng cuối, tự khắc phục
export default function AssurancePanel({ a, intents, network, revision, busy, canControl, canToggle, onCheck, onToggle }) {
  if (!a) return null
  const lv = a.last_verify
  const st = COMPLIANCE[a.state] ?? COMPLIANCE.unknown
  const waiting = a.state === 'unverified' ? (intents ?? []).filter((i) => i.enabled && i.compliance?.state === 'unverified') : []
  return (
    <div className="assure">
      <div className="assure-head">
        <span className={'badge ' + st.badge} title={waiting.length ? 'Các intent này vừa đổi nên chờ lượt kiểm chứng kế tiếp; các intent khác không bị ảnh hưởng' : 'Trạng thái tuân thủ của cả mạng'}>
          {waiting.length ? `Chờ kiểm chứng lại: ${waiting.slice(0, 5).map((i) => `#${i.id}`).join(', ')}${waiting.length > 5 ? ` và ${waiting.length - 5} intent khác` : ''}` : st.label}
        </span>
        <span>
          Đối chiếu cấu hình thật trên switch {a.interval > 0 ? <>mỗi {a.interval} giây</> : <>khi bấm (vòng tự động đang tắt)</>}
          {' · '}lần cuối: {a.checked_at ? fmtAgo(a.checked_at * 1000) : 'chưa có'}
          {' · '}{a.drift_total ? <b>{a.drift_total} điểm lệch</b> : 'không lệch'}
        </span>
        <span className="muted" title={`Lệch mức Cao sửa ngay; mức khác phải thấy ${a.confirm} lần liên tiếp. Tối đa ${a.max_fixes} lần trong ${minutes(a.window)}, quá thì dừng và cảnh báo.`}>
          Tự khắc phục: <b>{a.auto_fix ? 'bật' : 'tắt'}</b>
          {a.fixes.length > 0 && <> ({a.fixes.length}/{a.max_fixes} lần trong {minutes(a.window)})</>}
          {' · '}tự quay lui khi kiểm chứng lỗi: <b>{a.auto_rollback ? 'bật' : 'tắt'}</b>
        </span>
        <span>
          Kiểm chứng bằng ping {a.verify_interval > 0 ? <>mỗi {minutes(a.verify_interval)}</> : <>khi triển khai hoặc khi bấm (định kỳ đang tắt)</>}
          {' · '}lần cuối: {lv ? <>{fmtAgo(lv.time * 1000)} ({VERIFY_TRIGGERS[lv.trigger]?.toLowerCase() ?? lv.trigger}),{' '}
            <span className={'badge ' + (!lv.total ? '' : lv.passed === lv.total ? 'badge-success' : 'badge-danger')}>{lv.total ? `${lv.passed}/${lv.total} đạt` : 'Chưa kiểm chứng'}</span></> : 'chưa có'}
        </span>
        <span className="assure-actions">
          {canControl && (
            <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={onCheck} title="Đọc tag VLAN, luật chặn, IP thật và so với phiên bản đã triển khai (không tự sửa)">
              <Icon name="search" size={14} /> {busy === 'check' ? 'Đang đối chiếu...' : 'Đối chiếu ngay'}
            </button>
          )}
          {canToggle && (
            <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={onToggle}>
              {a.auto_fix ? 'Tắt tự khắc phục' : 'Bật tự khắc phục'}
            </button>
          )}
        </span>
      </div>
      {a.alert && (
        <div className="msg msg-error">
          <b>Cần người quản trị xử lý</b> ({fmtAgo(a.alert_at * 1000)}): {a.alert}
        </div>
      )}
      {a.verify_alert && (
        <div className="msg msg-error">
          <b>Kiểm chứng định kỳ không đạt</b> ({fmtAgo(a.verify_alert_at * 1000)}): {a.verify_alert}
        </div>
      )}
      <AiAssurance ai={a.ai} verifyAlert={a.verify_alert} />
      {a.error && <div className="msg msg-warning">Lần đối chiếu gần nhất không đọc được cấu hình: {a.error}</div>}
      {a.pending && (
        <div className="msg msg-warning">
          Có thay đổi chỉ lưu, chưa áp dụng: mạng đang chạy phiên bản #{a.deployed ?? '—'}, cấu hình hiện tại là #{revision}.
          Vòng Assurance giữ mạng theo bản đang chạy; bấm "Áp dụng lại toàn bộ" để triển khai bản mới.
        </div>
      )}
      {a.drift.length > 0 && (
        <div className="msg msg-warning">
          Lệch không thuộc intent nào (cấu hình thừa, intent đã xóa):
          <DriftList items={a.drift} />
        </div>
      )}
      {network && <VerifyHistory network={network} />}
    </div>
  )
}
