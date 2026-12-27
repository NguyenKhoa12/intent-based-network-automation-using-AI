import { Link } from 'react-router-dom'
import CodeBlock from '../ui/CodeBlock'
import DriftList from './DriftList'

// Thay đổi đã gửi thành yêu cầu, chưa lưu phiên bản, chưa đụng tới mạng
export function PendingNote({ request }) {
  if (!request) return null
  const add = request.proposal?.plan?.add ?? []
  const remove = request.proposal?.plan?.remove ?? []
  return (
    <div className="msg msg-warning">
      <b>Chờ phê duyệt — yêu cầu #{request.id}</b>: {request.summary}. Chưa lưu thành phiên bản và chưa thay đổi mạng; người có quyền
      duyệt ở <Link to={`/changes/requests?network=${encodeURIComponent(request.network)}`}>Quản lý thay đổi › Yêu cầu thay đổi</Link>,
      duyệt xong hệ thống kiểm tra lại rồi mới triển khai.
      {(add.length > 0 || remove.length > 0) && (
        <div className="small" style={{ marginTop: 4 }}>Thay đổi trên mạng khi được duyệt: {add.length} thao tác thêm, {remove.length} thao tác gỡ.</div>
      )}
    </div>
  )
}

// Bảng các phép kiểm chứng: mong đợi và (nếu đã chạy) kết quả thực tế.
export function VerifyTable({ checks, planned = false }) {
  if (!checks?.length) return <p className="muted small">Không có phép thử nào (thiếu host trong mạng đang chạy).</p>
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>Phép thử</th>
            <th>Mong đợi</th>
            {!planned && <th>Thực tế</th>}
            {!planned && <th>Kết quả</th>}
            <th>Lý do</th>
          </tr>
        </thead>
        <tbody>
          {checks.map((c) => (
            <tr key={`${c.src}-${c.dst}-${c.label ?? ''}`}>
              <td className="mono nowrap">{c.label ?? `${c.src} ping ${c.dst}`}</td>
              <td className="nowrap">{c.expect_text ?? (c.expect ? 'Liên lạc được' : 'Không liên lạc được')}</td>
              {!planned && (
                <td className="nowrap">
                  {c.kind === 'path' || c.kind === 'bandwidth' || c.kind === 'config'
                    ? c.actual_text ?? '—'
                    : c.reachable == null ? '—' : c.reachable ? 'Liên lạc được' : 'Không liên lạc được'}
                </td>
              )}
              {!planned && (
                <td>
                  <span className={'badge ' + (c.ok ? 'badge-success' : 'badge-danger')}>{c.ok ? 'Đạt' : 'Không đạt'}</span>
                </td>
              )}
              <td className="muted small">{c.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// Kết quả kiểm chứng (đạt / tổng)
export function VerifySummary({ verify }) {
  if (!verify) return <span className="muted">Chưa kiểm chứng</span>
  if (!verify.total) return <span className="badge" title="Không có phép thử nào chạy được nên không tính là đạt">Chưa kiểm chứng</span>
  const all = verify.passed === verify.total
  return (
    <span className={'badge ' + (all ? 'badge-success' : 'badge-danger')} title={`${verify.passed}/${verify.total} phép thử đạt`}>
      {verify.passed}/{verify.total} đạt
    </span>
  )
}

// Kết quả áp dụng: số intent, số lệnh cấu hình / lệnh thay đổi thực tế, lỗi, phần còn lệch sau khi đọc lại
function ApplySummary({ apply }) {
  if (!apply) return null
  if (!apply.applied) return <div className="msg msg-warning">Chưa áp dụng lên mạng: {apply.reason}</div>
  const changes = apply.changes ?? []
  return (
    <>
      <div className={'msg ' + (apply.failed?.length || apply.reset_errors?.length || apply.drift?.length ? 'msg-warning' : 'msg-success')}>
        Áp dụng lên mạng <b>{apply.network}</b>: {apply.ok}/{apply.total} intent, {apply.commands} lệnh cấu hình
        {apply.changes && <> — chỉ chạy <b>{changes.length}</b> lệnh thay đổi (phần chênh lệch)</>}, {apply.duration_ms} ms.
      </div>
      {apply.failed?.map((f) => (
        <div key={f.id} className="msg msg-error">
          Intent #{f.id} ({f.summary}): {f.error}
        </div>
      ))}
      {apply.reset_errors?.map((e) => (
        <div key={e} className="msg msg-error">Lỗi khi gỡ cấu hình thừa: {e}</div>
      ))}
      {apply.drift?.length > 0 && (
        <div className="msg msg-warning">
          Đọc lại cấu hình sau khi áp dụng còn {apply.drift.length} điểm lệch:
          <DriftList items={apply.drift} />
        </div>
      )}
      {changes.length > 0 && (
        <details className="mt small">
          <summary>Lệnh thay đổi đã chạy ({changes.length})</summary>
          <CodeBlock lines={changes} />
        </details>
      )}
    </>
  )
}

// Nội dung kết quả (không có khung thẻ): dùng lại trong ô tạo intent
export function IntentResultBody({ result }) {
  const { apply, verify, rollback, check } = result
  return (
    <>
      <PendingNote request={result.pending ? result.request : null} />
      <ApplySummary apply={apply} />

      {check && (
        <div className={'msg ' + (check.drift.length ? 'msg-error' : 'msg-success')}>
          {check.drift.length
            ? <>Cấu hình thật trên switch lệch {check.drift.length} điểm so với phiên bản #{check.revision} đã triển khai:</>
            : <>Cấu hình thật trên switch khớp phiên bản #{check.revision} đã triển khai ({check.duration_ms} ms).</>}
          <DriftList items={check.drift} />
        </div>
      )}
      {check?.fix?.length > 0 && (
        <div className="mt">
          <p className="small muted" style={{ margin: '0 0 6px' }}>
            Khắc phục (vòng Assurance tự làm, hoặc bấm "Áp dụng lại toàn bộ") — chỉ chạy các lệnh:
          </p>
          <CodeBlock lines={check.fix} />
        </div>
      )}

      {verify?.error && <div className="msg msg-warning mt">{verify.error.startsWith('Chưa kiểm chứng') ? verify.error : `Chưa kiểm chứng được: ${verify.error}`}</div>}
      {verify?.unverified?.length > 0 && (
        <div className="msg msg-warning mt">
          Chưa kiểm chứng intent {verify.unverified.map((n) => `#${n}`).join(', ')}: không có phép thử nào chạy được nên không tính là đạt.
        </div>
      )}
      {verify?.total > 0 && (
        <div className="mt">
          <div className={'msg ' + (verify.passed === verify.total ? 'msg-success' : 'msg-error')}>
            Kiểm chứng trên mạng thật: <b>{verify.passed}/{verify.total}</b> phép thử đạt — độ chính xác {verify.accuracy}%.
          </div>
          {verify.intents.map((it) => (
            <div key={it.id} className="mt">
              <div className="small" style={{ marginBottom: 6 }}>
                <b>#{it.id}</b> {it.summary}
              </div>
              <VerifyTable checks={it.checks} />
            </div>
          ))}
        </div>
      )}

      {rollback && (
        <div className="mt">
          <div className={'msg ' + (rollback.done ? 'msg-error' : 'msg-warning')}>
            Kiểm chứng sau triển khai không đạt: {rollback.reason}.{' '}
            {rollback.done
              ? <>Đã <b>tự quay lại {rollback.to ? `phiên bản #${rollback.to}` : 'lúc chưa có cấu hình'}</b> (lưu thành phiên bản #{rollback.revision}); thay đổi vừa rồi vẫn còn trong lịch sử phiên bản.</>
              : <>Không tự quay lại được: {rollback.error}</>}
          </div>
          {rollback.apply && <div className="mt"><ApplySummary apply={rollback.apply} /></div>}
        </div>
      )}
    </>
  )
}

// Kết quả sau một thao tác: { title, apply, verify, rollback, check, pending, request } (phản hồi của backend)
export default function IntentResult({ result, onClose }) {
  if (!result) return null
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-head">
        <div>
          <h2>{result.pending ? `Đã gửi yêu cầu phê duyệt #${result.request.id}` : result.title}</h2>
          {result.revision && <p>Đã lưu thành phiên bản cấu hình #{result.revision}{result.request && ` (duyệt yêu cầu #${result.request.id})`}</p>}
        </div>
        {onClose && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>Đóng</button>
        )}
      </div>
      <div className="card-body">
        <IntentResultBody result={result} />
      </div>
    </div>
  )
}
