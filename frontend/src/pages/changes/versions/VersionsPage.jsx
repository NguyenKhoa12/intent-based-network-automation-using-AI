import { useCallback, useEffect, useState } from 'react'
import TablePage from '../../../components/ui/TablePage'
import Modal from '../../../components/ui/Modal'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Icon from '../../../components/ui/Icon'
import { PolicyView } from '../../../components/intent/PolicyView'
import { toast } from '../../../components/ui/toast'
import { getRevision, listRevisions, pendingNote, refreshIntents, rollbackRevision } from '../../../api/intents'
import { fmtTime } from '../../../utils/format'
import IntentResult from '../../../components/intent/IntentResult'
import RevisionDiff, { IntentLine } from '../../../components/intent/RevisionDiff'
import { useCan } from '../../../auth/useCan'
import { useIntentView } from '../../../data/useIntentView'

// Giây -> chuỗi thời gian
const ts = (sec) => fmtTime(sec * 1000)
// Mã phiên rút gọn
const shortSid = (sid) => (sid ? sid.slice(0, 6) : '—')
// Ai duyệt phiên bản: qua yêu cầu chờ duyệt, tự duyệt (bước phê duyệt tắt), hệ thống
const approver = (r) =>
  !r.approved_by ? <span className="muted">— (trước khi có bước phê duyệt)</span>
    : r.request_id ? <>{r.approved_by} <span className="muted small">(yêu cầu #{r.request_id})</span></>
      : r.approved_by === r.username ? <>{r.approved_by} <span className="muted small">(tự duyệt, bước phê duyệt tắt)</span></>
        : r.approved_by

// Số intent thêm / bỏ / đổi của một phiên bản
function ChangeChips({ changes }) {
  if (!changes) return null
  const parts = [
    ['added', '+', 'badge-success', 'thêm'],
    ['removed', '−', 'badge-danger', 'bỏ'],
    ['changed', '~', 'badge-warning', 'đổi'],
  ].filter(([k]) => changes[k])
  if (!parts.length) return <span className="muted small">không đổi</span>
  return (
    <span className="nowrap">
      {parts.map(([k, sign, cls, word]) => (
        <span key={k} className={'badge ' + cls} style={{ marginRight: 4 }} title={`${changes[k]} intent ${word}`}>{sign}{changes[k]}</span>
      ))}
    </span>
  )
}

// Hộp chi tiết một phiên bản cấu hình
function RevisionModal({ id, onClose }) {
  const [rev, setRev] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    getRevision(id).then(setRev, (e) => setError(e.message))
  }, [id])

  return (
    <Modal title={`Phiên bản #${id}`} onClose={onClose} wide>
      <div className="modal-body">
        {error && <div className="msg msg-error">{error}</div>}
        {!rev && !error && <p className="muted">Đang tải...</p>}
        {rev && (
          <>
            <dl className="kv">
              <dt>Mạng</dt><dd>{rev.network_label}</dd>
              <dt>Thời gian</dt><dd>{ts(rev.time)}</dd>
              <dt>Người thực hiện</dt><dd>{rev.username} <span className="muted small">(phiên {shortSid(rev.sid)})</span></dd>
              <dt>Người duyệt</dt><dd>{approver(rev)}</dd>
              <dt>Thao tác</dt><dd>{rev.action_label}: {rev.summary}</dd>
              <dt>Dựa trên</dt><dd>{rev.based_on ? `phiên bản #${rev.based_on}` : '— (phiên bản đầu tiên của mạng này)'}</dd>
            </dl>

            <h4 style={{ margin: '14px 0 8px' }}>Thay đổi so với phiên bản trước</h4>
            <RevisionDiff diff={rev.diff} />

            <h4 style={{ margin: '14px 0 8px' }}>
              Chính sách đã dịch (lưu cùng phiên bản)
              {rev.policy && <span className="muted small"> — {rev.policy.plan?.intents?.length ?? 0} intent trong kế hoạch, mã {rev.policy.digest?.slice(0, 10)}{rev.policy.backfilled && ', dịch bù cho phiên bản cũ'}</span>}
            </h4>
            <PolicyView policy={rev.policy?.policy} />

            <h4 style={{ margin: '14px 0 8px' }}>Toàn bộ cấu hình ở phiên bản này ({rev.snapshot.length} intent)</h4>
            {rev.snapshot.length ? (
              <ul className="small" style={{ margin: '0 0 12px', paddingLeft: 18 }}>
                {rev.snapshot.map((i) => <li key={i.id}><IntentLine intent={i} /></li>)}
              </ul>
            ) : (
              <p className="muted small">Không có intent nào.</p>
            )}
          </>
        )}
      </div>
    </Modal>
  )
}

// Danh sách phiên bản cấu hình, quay lại bản cũ
function Versions({ top, network, canWrite, onResult }) {
  const [state, setState] = useState({ data: null, error: '' })
  const [viewing, setViewing] = useState(null)
  const [confirm, setConfirm] = useState(null)

  const reload = useCallback(
    () => listRevisions(network).then((data) => setState({ data, error: '' }), (e) => setState((s) => ({ ...s, error: e.message }))),
    [network],
  )
  useEffect(() => {
    reload()
  }, [reload])
  const { data, error } = state

  const rollback = async (id) => {
    try {
      const r = await rollbackRevision(id)
      onResult({ title: r.summary, ...r })
      toast(pendingNote(r) ?? `Đã quay lại phiên bản #${id}`)
    } catch (e) {
      toast(e.message, 'error')
    }
    reload()
    refreshIntents()
  }

  const rows = (data?.revisions ?? []).map((r) => [
    <span key="id" className="nowrap"><b>#{r.id}</b>{r.current && <span className="badge badge-primary" style={{ marginLeft: 6 }}>Hiện tại</span>}</span>,
    <span key="t" className="small nowrap">{ts(r.time)}</span>,
    <span key="u">{r.username}<div className="muted small">phiên {shortSid(r.sid)}{r.request_id && <> · duyệt: {r.approved_by}</>}</div></span>,
    r.action_label,
    <span key="s" className="small">{r.summary}</span>,
    <ChangeChips key="c" changes={r.changes} />,
    <span key="n" className="small nowrap">{r.enabled}/{r.intents} bật</span>,
    <div key="a" className="row-actions">
      <button type="button" className="btn btn-ghost btn-sm" onClick={() => setViewing(r.id)}>Xem</button>
      <button
        type="button"
        className="btn btn-ghost btn-sm"
        disabled={!canWrite || r.current}
        title={r.current ? 'Đây là phiên bản hiện tại của mạng này' : 'Đưa cấu hình của mạng này về đúng phiên bản này'}
        onClick={() => setConfirm(r)}
      >
        <Icon name="refresh" size={14} /> Quay lại
      </button>
    </div>,
  ])

  return (
    <>
      <TablePage
        top={
          <>
            {top}
            <div className="demo-note" role="note">
              <b>Mỗi mạng có lịch sử phiên bản riêng.</b> Mỗi lần tạo, sửa, bật/tắt, xóa intent hoặc quay lại đều tạo một phiên bản cấu hình mới
              (lưu toàn bộ cấu hình lúc đó, người thực hiện, phiên đăng nhập). Quay lại phiên bản cũ không xóa lịch sử: hệ thống tạo phiên bản mới
              giống bản cũ, và nếu mạng đang chạy thì áp dụng lại ngay.
            </div>
          </>
        }
        columns={['Phiên bản', 'Thời gian', 'Người dùng', 'Thao tác', 'Nội dung', 'Thay đổi', 'Intent', '']}
        rows={rows}
        emptyTitle={error || (data ? 'Mạng này chưa có phiên bản cấu hình nào' : 'Đang tải...')}
        extraActions={<button type="button" className="btn btn-ghost" onClick={reload}><Icon name="refresh" size={16} /> Tải lại</button>}
      />
      {viewing && <RevisionModal id={viewing} onClose={() => setViewing(null)} />}
      {confirm && (
        <ConfirmModal
          title={`Quay lại phiên bản #${confirm.id}`}
          message={`Đưa cấu hình intent của ${confirm.network_label} về đúng phiên bản #${confirm.id} (${confirm.summary})? Nếu mạng này đang chạy thì áp dụng lại ngay. Lịch sử vẫn được giữ, có thể quay lại phiên bản hiện tại sau.`}
          confirmLabel="Quay lại"
          danger={false}
          onConfirm={() => rollback(confirm.id)}
          onClose={() => setConfirm(null)}
        />
      )}
    </>
  )
}

// Trang Phiên bản cấu hình
export default function VersionsPage() {
  const { key, last, setLast } = useIntentView()
  const canWrite = useCan('config.write')
  const result = <IntentResult result={last} onClose={() => setLast(null)} />
  if (!key) return <div className="page">{result}</div>
  return <Versions key={key} top={result} network={key} canWrite={canWrite} onResult={setLast} />
}
