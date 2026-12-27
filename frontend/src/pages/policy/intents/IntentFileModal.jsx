import { useRef, useState } from 'react'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import TypePill from '../../../components/ui/TypePill'
import { toast } from '../../../components/ui/toast'
import { ConfirmList } from '../../../components/intent/IntentAi'
import { RISK } from '../../../api/ai'
import { getIntentFileSample, importIntentFile, previewIntentFile, refreshIntents } from '../../../api/intents'
import { downloadText } from '../../../utils/format'

const MIME = { yaml: 'application/yaml', json: 'application/json' }

// Tải file khai báo mẫu
async function downloadSample() {
  try {
    const s = await getIntentFileSample()
    downloadText(s.filename, s.content, MIME.yaml)
  } catch (e) {
    toast(e.message, 'error')
  }
}

// Một dòng kết quả kiểm tra của một mục trong file
function ItemRow({ it }) {
  const bad = it.errors.length > 0
  return (
    <tr>
      <td className="mono">{it.index}</td>
      <td className="small">
        {it.kind === 'text' ? 'Câu tiếng Việt' : it.kind === 'struct' ? 'Khai báo type + params' : '—'}
        {it.enabled === false && <div className="muted">tắt (enabled: false)</div>}
      </td>
      <td>
        {it.type && <><TypePill type={it.type} params={it.params} /> </>}
        {it.summary ?? <span className="muted">{it.text ?? '—'}</span>}
        {it.kind === 'text' && it.text && <div className="small muted">"{it.text}"</div>}
      </td>
      <td>
        <span className={'badge ' + (bad ? 'badge-danger' : 'badge-success')}>{bad ? 'Lỗi' : 'Đạt'}</span>
        {it.fallback && <div className="small text-warn" title="Không dùng được LLM nên câu này do học máy đọc">dự phòng</div>}
      </td>
      <td className="small">
        {it.errors.map((m) => <div key={m} style={{ color: 'var(--danger)' }}>{m}</div>)}
        {it.warnings.map((m) => <div key={m} className="muted">{m}</div>)}
      </td>
    </tr>
  )
}

// Hộp thoại nhập intent từ file khai báo YAML / JSON: chọn file, kiểm tra từng mục, gửi thành một thay đổi
export default function IntentFileModal({ network, bypass, onClose, onDone }) {
  const fileRef = useRef(null)
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const [confirmed, setConfirmed] = useState(false)

  const check = async (f) => {
    setBusy('check')
    setError('')
    setPreview(null)
    setConfirmed(false)
    try {
      setPreview(await previewIntentFile(network, f.content, f.name))
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy('')
    }
  }
  const pick = (e) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    if (f.size > 200_000) {
      setError('File quá lớn (tối đa 200 KB).')
      return
    }
    f.text().then((content) => {
      const next = { name: f.name, content }
      setFile(next)
      check(next)
    })
  }
  const submit = async (apply) => {
    setBusy(apply ? 'apply' : 'save')
    try {
      const items = preview.items.map((it) => ({ kind: it.kind, text: it.text, enabled: it.enabled, ...it.parsed }))
      const r = await importIntentFile(network, items, preview.mode, preview.filename, apply, confirmed)
      toast(r.pending ? `Đã gửi yêu cầu phê duyệt #${r.request.id}` : r.summary)
      onDone({ title: r.summary, ...r })
      onClose()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy('')
      refreshIntents()
    }
  }

  const p = preview
  const waiting = p?.confirm?.length > 0 && !confirmed
  const nBad = p ? p.items.filter((it) => it.errors.length).length : 0
  const risk = p?.risk && (RISK[p.risk.level] ?? { label: p.risk.level, badge: '' })
  return (
    <Modal title="Nhập intent từ file khai báo" wide="xl" onClose={onClose}>
      <div className="modal-body">
        <p className="small" style={{ marginTop: 0 }}>
          File <b>YAML</b> (.yaml, .yml) hoặc <b>JSON</b> (.json), mỗi mục là một intent: câu tiếng Việt (<code>text</code>) hoặc khai báo
          {' '}<code>type</code> + <code>params</code>. Hệ thống kiểm tra từng mục như khi gõ ở ô intent; cả file thành <b>một</b> thay đổi —
          chỉ cần một mục lỗi là không nhập gì.
        </p>
        <div className="page-actions" style={{ justifyContent: 'flex-start', margin: '10px 0 12px' }}>
          <input ref={fileRef} type="file" accept=".yaml,.yml,.json,application/json,application/yaml,text/yaml" style={{ display: 'none' }} onChange={pick} />
          <button type="button" className="btn btn-sm" disabled={!!busy} onClick={() => fileRef.current?.click()}>
            <Icon name="upload" size={14} /> {file ? 'Chọn file khác...' : 'Chọn file...'}
          </button>
          {file && (
            <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={() => check(file)}>
              <Icon name="refresh" size={14} /> Kiểm tra lại
            </button>
          )}
          <button type="button" className="btn btn-ghost btn-sm" onClick={downloadSample}>
            <Icon name="download" size={14} /> Tải file mẫu
          </button>
          {file && <span className="small muted">{file.name}</span>}
        </div>

        {busy === 'check' && <div className="msg msg-info">Đang kiểm tra file{file?.content.includes('text:') ? ' (câu tiếng Việt cần vài giây mỗi câu)' : ''}...</div>}
        {error && <div className="msg msg-error">{error}</div>}

        {p && (
          <>
            <div className={'msg ' + (p.ok ? 'msg-success' : 'msg-error')}>
              {p.ok
                ? <>Cả {p.items.length} mục đạt. Chế độ <b>{p.mode === 'them' ? 'thêm' : 'thay thế'}</b> ({p.mode_label}): thêm <b>{p.added}</b> intent{p.removed.length > 0 && <>, bỏ <b>{p.removed.length}</b> intent đang có</>}.</>
                : <>{nBad}/{p.items.length} mục lỗi — sửa file rồi bấm "Kiểm tra lại". Chưa có gì được lưu.</>}
            </div>
            {p.ok && p.removed.length > 0 && (
              <div className="msg msg-warning">
                Sẽ bỏ: {p.removed.map((r) => `#${r.id} ${r.summary}`).join(' · ')}
              </div>
            )}
            {risk && (
              <div className="small" style={{ margin: '8px 0' }}>
                Mức rủi ro của thay đổi: <span className={'badge ' + risk.badge}>{risk.label}</span>{' '}
                <span className="muted">{p.risk.reasons?.join('; ')}</span>
              </div>
            )}
            <div className="table-wrap" style={{ maxHeight: 380, overflowY: 'auto' }}>
              <table className="table">
                <thead>
                  <tr><th>#</th><th>Cách viết</th><th>Intent hệ thống hiểu</th><th>Kết quả</th><th>Lỗi / cảnh báo</th></tr>
                </thead>
                <tbody>
                  {p.items.map((it) => <ItemRow key={it.index} it={it} />)}
                </tbody>
              </table>
            </div>
            {p.ok && <ConfirmList items={p.confirm} confirmed={confirmed} setConfirmed={setConfirmed} disabled={!!busy} />}
            <p className="field-hint">
              {p.approval
                ? 'Bước phê duyệt đang bật: cả file thành một yêu cầu chờ duyệt; duyệt xong mới lưu thành phiên bản, áp dụng và kiểm chứng (không đạt thì tự quay lại).'
                : bypass
                  ? 'Bước phê duyệt đang bật, bạn là Super Admin nên không phải chờ duyệt: cả file lưu ngay thành một phiên bản mới, vẫn ghi vào yêu cầu thay đổi.'
                  : 'Bước phê duyệt đang tắt: cả file lưu ngay thành một phiên bản mới.'}
            </p>
          </>
        )}
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
        {p?.approval ? (
          <button type="button" className="btn" disabled={!p.ok || waiting || !!busy} onClick={() => submit(true)}>
            {busy === 'apply' ? 'Đang gửi...' : 'Gửi duyệt'}
          </button>
        ) : (
          <>
            <button type="button" className="btn btn-ghost" disabled={!p?.ok || waiting || !!busy} onClick={() => submit(false)}>
              {busy === 'save' ? 'Đang lưu...' : 'Chỉ lưu'}
            </button>
            <button type="button" className="btn" disabled={!p?.ok || waiting || !!busy} onClick={() => submit(true)}>
              {busy === 'apply' ? 'Đang áp dụng...' : 'Lưu và áp dụng'}
            </button>
          </>
        )}
      </div>
    </Modal>
  )
}
