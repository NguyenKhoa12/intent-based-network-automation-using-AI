import { useCallback, useEffect, useState } from 'react'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { addTestItem, deleteTestItem, getTestEval, getTestSet, startTestEval, suggestTestItem } from '../../../api/nlu'
import { fmtTime } from '../../../utils/format'

const GOLD_TYPES = [
  ['vlan', 'VLAN'], ['block', 'Chặn truy cập giữa 2 host'], ['lan', 'LAN (dải IP riêng)'], ['lan_add', 'Thêm vào LAN'],
  ['lan_delete', 'Xóa LAN'], ['route', 'Định tuyến giữa VLAN / LAN'], ['acl', 'ACL trên router gateway'],
  ['qos', 'QoS'], ['sdwan', 'SD-WAN (chọn đường)'], ['', 'Phải từ chối (ngoài phạm vi)'],
]
const GROUP_LABEL = { toan_bo: 'Toàn bộ', 'co-san': 'Câu có sẵn', 'cach-noi-moi': 'Câu có sẵn, cách nói khác', 'qos-acl-dinh-tuyen': 'Câu có sẵn về QoS, ACL, định tuyến', 'người viết': 'Câu người viết' }
// Chuỗi tỉ lệ a/n kèm phần trăm
const pct = (a, n) => (n ? `${a}/${n} (${((100 * a) / n).toFixed(1).replace('.', ',')}%)` : '-')

// Bảng kết quả chấm tập kiểm tra
function EvalTable({ results }) {
  return Object.entries(results).map(([group, rows]) => (
    <div key={group} style={{ marginTop: 12 }}>
      <div className="small" style={{ fontWeight: 600, marginBottom: 4 }}>{GROUP_LABEL[group] ?? group} — {Object.values(rows)[0]?.n ?? 0} câu</div>
      <div className="table-wrap">
        <table className="table">
          <thead><tr><th>Bộ hiểu câu</th><th>Đúng loại</th><th>Đúng hoàn toàn</th><th>Tham số F1</th><th>ms / câu</th></tr></thead>
          <tbody>
            {Object.entries(rows).map(([name, r]) => (
              <tr key={name}>
                <td>{name}</td>
                <td>{pct(r.type_ok, r.n)}</td>
                <td><b>{pct(r.exact, r.n)}</b></td>
                <td>{r.f1.toFixed(2).replace('.', ',')}</td>
                <td>{r.ms.toFixed(1).replace('.', ',')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  ))
}

// Tập kiểm tra bộ hiểu câu: thêm câu, chấm, xem kết quả
export default function NluTestSet({ canEdit }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [text, setText] = useState('')
  const [gold, setGold] = useState(null)
  const [busy, setBusy] = useState('')
  const [withLlm, setWithLlm] = useState(false)
  const [job, setJob] = useState(null)
  const [removing, setRemoving] = useState(null)

  const load = useCallback(() => getTestSet().then((d) => { setData(d); setJob(d.eval) }).catch((e) => setError(e.status === 404
    ? 'Backend đang chạy bản cũ, chưa có API tập câu người viết: chép code backend mới lên máy chạy rồi restart netlab-backend.'
    : e.message)), [])
  useEffect(() => { load() }, [load])

  const running = job?.state === 'running'
  useEffect(() => {
    if (!running) return
    const t = setInterval(() => getTestEval().then(setJob).catch(() => {}), 2000)
    return () => clearInterval(t)
  }, [running])

  const suggest = async () => {
    setBusy('suggest')
    try {
      const r = await suggestTestItem({ text })
      setGold({ type: r.type ?? '', params: r.params ? JSON.stringify(r.params, null, 1) : '', hint: r.type ? `${r.parser}: ${r.summary}` : r.message })
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy('')
  }

  const add = async (e) => {
    e.preventDefault()
    let params = null
    if (gold.type) {
      try {
        params = JSON.parse(gold.params || '{}')
      } catch {
        toast('Tham số không phải JSON hợp lệ', 'error')
        return
      }
    }
    setBusy('add')
    try {
      await addTestItem({ text, type: gold.type || null, params })
      toast('Đã thêm câu vào tập kiểm tra')
      setText('')
      setGold(null)
      load()
    } catch (err) {
      toast(err.message, 'error')
    }
    setBusy('')
  }

  const run = async () => {
    try {
      setJob(await startTestEval({ llm: withLlm }))
    } catch (e) {
      toast(e.message, 'error')
    }
  }

  if (error) return <div className="msg msg-error">{error}</div>
  if (!data) return null
  const items = data.items

  return (
    <section className="card g-card" style={{ marginTop: 16 }}>
      <header className="g-card-head">
        <h2>Tập câu kiểm tra do người viết</h2>
        <p>
          Câu intent do người thật tự nghĩ ra (không chép ví dụ trên website), kèm đáp án đúng. Dùng để đo độ chính xác của
          bộ hiểu câu trên câu người thật nói — tách riêng khỏi {data.base_count} câu có sẵn. Đáp án là thứ dùng
          để chấm: nút Gợi ý chỉ điền sẵn, phải tự kiểm tra lại cho đúng ý câu.
        </p>
      </header>
      <div className="card-body">
        {canEdit && (
          <form onSubmit={add}>
            <div className="field">
              <label htmlFor="ts-text">Câu intent</label>
              <span className="inline-fields">
                <input id="ts-text" className="input" style={{ flex: 1, minWidth: 220 }} maxLength={300} value={text} placeholder="Gõ câu như khi ra lệnh cho hệ thống" onChange={(e) => { setText(e.target.value); setGold(null) }} />
                <button type="button" className="btn btn-ghost" disabled={!text.trim() || !!busy} onClick={suggest}>{busy === 'suggest' ? 'Đang hiểu...' : 'Gợi ý đáp án'}</button>
                {!gold && <button type="button" className="btn btn-ghost" disabled={!text.trim()} onClick={() => setGold({ type: 'vlan', params: '{}', hint: '' })}>Tự nhập đáp án</button>}
              </span>
            </div>
            {gold && (
              <>
                {gold.hint && <div className="small muted" style={{ marginBottom: 8 }}>Gợi ý — {gold.hint}</div>}
                <div className="form-grid">
                  <div className="field">
                    <label htmlFor="ts-type">Đáp án: loại</label>
                    <select id="ts-type" className="input" value={gold.type} onChange={(e) => setGold({ ...gold, type: e.target.value })}>
                      {GOLD_TYPES.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
                    </select>
                  </div>
                  {gold.type && (
                    <div className="field full">
                      <label htmlFor="ts-params">Đáp án: tham số (JSON)</label>
                      <textarea id="ts-params" className="input mono" rows={5} value={gold.params} onChange={(e) => setGold({ ...gold, params: e.target.value })} />
                    </div>
                  )}
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button type="submit" className="btn" disabled={!!busy}><Icon name="plus" size={14} /> Thêm vào tập</button>
                  <button type="button" className="btn btn-ghost" onClick={() => setGold(null)}>Bỏ</button>
                </div>
              </>
            )}
          </form>
        )}

        <h3 className="small" style={{ margin: '18px 0 6px', fontWeight: 600 }}>{items.length} câu người viết</h3>
        {items.length > 0 ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Câu</th><th>Đáp án</th><th>Người nhập</th>{canEdit && <th aria-label="Xóa" />}</tr></thead>
              <tbody>
                {items.map((it) => (
                  <tr key={it.id}>
                    <td>{it.text}</td>
                    <td>
                      {it.summary || it.type}
                      {it.params && <div className="small muted mono">{JSON.stringify(it.params)}</div>}
                    </td>
                    <td className="small">{it.tac_gia}<div className="muted">{fmtTime(it.luc * 1000)}</div></td>
                    {canEdit && <td><button type="button" className="icon-btn" aria-label={`Xóa câu "${it.text}"`} onClick={() => setRemoving(it)}><Icon name="trash" size={15} /></button></td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="small muted">Chưa có câu nào. File lưu trên máy chạy backend: <code>{data.file}</code></p>
        )}

        <h3 className="small" style={{ margin: '18px 0 6px', fontWeight: 600 }}>Đánh giá</h3>
        <span className="inline-fields">
          <label className="small" style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input type="checkbox" checked={withLlm} onChange={(e) => setWithLlm(e.target.checked)} /> Có LLM đang chọn (gọi thật, mỗi câu vài giây)
          </label>
          <button type="button" className="btn btn-ghost" disabled={!canEdit || running} onClick={run}><Icon name="play" size={14} /> {running ? 'Đang chạy...' : 'Chạy đánh giá'}</button>
        </span>
        {running && (
          <div className="small muted" style={{ marginTop: 8 }}>Đã hiểu {job.done}/{job.total} lượt câu{job.use_llm ? ` (có LLM ${job.llm?.model})` : ''}...</div>
        )}
        {job?.state === 'error' && <div className="msg msg-error" style={{ marginTop: 8 }}>{job.error}</div>}
        {job?.state === 'done' && job.results && (
          <>
            <div className="small muted" style={{ marginTop: 8 }}>
              Lượt chạy lúc {fmtTime(job.finished * 1000)} bởi {job.by}: {job.sizes?.co_san} câu có sẵn + {job.sizes?.nguoi} câu người viết
              {job.llm ? ` · LLM ${job.llm.label} (${job.llm.model})` : ''}
            </div>
            <EvalTable results={job.results} />
          </>
        )}
      </div>
      {removing && (
        <ConfirmModal
          title="Xóa câu kiểm tra"
          message={`Xóa câu "${removing.text}" khỏi tập kiểm tra?`}
          confirmLabel="Xóa"
          danger
          onConfirm={async () => {
            try {
              await deleteTestItem(removing.id)
              load()
            } catch (e) {
              toast(e.message, 'error')
            }
            setRemoving(null)
          }}
          onClose={() => setRemoving(null)}
        />
      )}
    </section>
  )
}
