import { useState } from 'react'
import FixSuggestions from '../../../components/intent/FixSuggestions'
import { IntentResultBody, VerifyTable } from '../../../components/intent/IntentResult'
import { SdwanForm } from '../../../components/intent/SdwanForm'
import CodeBlock from '../../../components/ui/CodeBlock'
import { toast } from '../../../components/ui/toast'
import { createIntent, pendingNote, previewIntent, refreshIntents, rollbackNote, updateIntent } from '../../../api/intents'
import { emptySdwan, sdwanSentence } from '../../../utils/sdwan'

// Chính sách SD-WAN (params của intent) -> giá trị biểu mẫu
const formOf = (p) => ({
  app: p.app, site: p.site ?? '', peer: p.peer ?? '', mode: p.balance?.length ? 'balance' : 'single', preferred: p.preferred,
  balance: p.balance ?? [], fallback: p.fallback ?? '',
  latency: String(p.sla.latency), jitter: String(p.sla.jitter), loss: String(p.sla.loss),
})

// Form tạo / sửa chính sách SD-WAN
export default function PolicyCreator({ networkKey, sites, allSites, hub, apps }) {
  const [f, setF] = useState(emptySdwan)
  const [preview, setPreview] = useState(null)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState('')
  const [editId, setEditId] = useState(null)
  const sentence = sdwanSentence(f)
  const change = (v) => {
    setF(v)
    setPreview(null)
    setResult(null)
  }
  const analyze = async (text = sentence, id = editId) => {
    setBusy('preview')
    try {
      setPreview(await previewIntent(text, networkKey, id ?? undefined))
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy('')
  }
  const applyFix = (fix) => {
    if (fix.type === 'sdwan') setF(formOf(fix.params))
    setEditId(fix.edit_id ?? null)
    setResult(null)
    analyze(fix.text, fix.edit_id ?? null)
  }
  const save = async () => {
    setBusy('save')
    try {
      const r = editId ? { id: editId, ...(await updateIntent(editId, networkKey, { text: preview.text })) } : await createIntent(preview.text, networkKey, true)
      setResult({ ...r, title: `${editId ? 'Đã sửa' : 'Đã tạo'} intent #${r.id}: ${preview.summary}` })
      if (r.pending) toast(pendingNote(r))
      else if (r.rollback) toast(rollbackNote(r), 'error')
      else toast(`${editId ? 'Đã sửa' : 'Đã tạo'} chính sách (intent #${r.id})`)
      setPreview(null)
      setEditId(null)
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy('')
    refreshIntents()
  }
  return (
    <div className="card">
      <div className="card-head">
        <div><h2>Thêm chính sách</h2><p>Lưu thành intent SD-WAN: qua cùng bước kiểm tra, có phiên bản và kiểm chứng như mọi intent.</p></div>
      </div>
      <div className="card-body">
        <SdwanForm value={f} onChange={change} sites={sites} allSites={allSites} hub={hub} apps={apps} network={networkKey} />
        <p className="small" style={{ margin: 0 }}>Câu intent: <b>{sentence}</b></p>
        {editId && (
          <div className="msg msg-info mt">
            Đang sửa intent #{editId} theo đề xuất: lưu sẽ thay chính sách cũ bằng chính sách trong biểu mẫu.{' '}
            <button type="button" className="link-btn" onClick={() => { setEditId(null); setPreview(null) }}>Bỏ, tạo chính sách mới</button>
          </div>
        )}
        <div className="mt" style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="btn btn-ghost" disabled={!!busy} onClick={() => analyze()}>{busy === 'preview' ? 'Đang phân tích...' : 'Xem trước'}</button>
          <button type="button" className="btn" disabled={!preview || preview.errors.length > 0 || !!busy} onClick={save}>{busy === 'save' ? 'Đang áp dụng...' : editId ? `Sửa intent #${editId} và áp dụng` : 'Lưu và áp dụng'}</button>
        </div>
        {preview && (
          <div className="mt">
            <dl className="kv" style={{ marginBottom: 12 }}><dt>Hiểu là</dt><dd><b>{preview.summary}</b></dd></dl>
            {preview.errors.map((e) => <div key={e} className="msg msg-error">{e}</div>)}
            {preview.errors.length > 0 && <FixSuggestions fixes={preview.fixes} network={networkKey} onUse={applyFix} disabled={!!busy} />}
            {preview.warnings.map((w) => <div key={w} className="msg msg-warning">{w}</div>)}
            <h4 style={{ margin: '14px 0 8px' }}>Lệnh sẽ chạy trên router biên</h4>
            <CodeBlock lines={preview.commands} />
            <h4 style={{ margin: '14px 0 8px' }}>Kiểm chứng sau khi áp dụng</h4>
            <VerifyTable checks={preview.checks} planned />
          </div>
        )}
        {result && <div className="mt"><IntentResultBody result={result} /></div>}
      </div>
    </div>
  )
}
