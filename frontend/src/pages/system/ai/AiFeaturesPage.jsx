import { useEffect, useMemo, useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import { toast } from '../../../components/ui/toast'
import { feedbackToTestset, getAiFeatures, getFeedback, saveAiFeatures, setFeedbackStatus } from '../../../api/ai'
import { refreshAiSettings } from '../../../api/useAiSettings'
import { fmtTime } from '../../../utils/format'
import { useAuth } from '../../../auth/useAuth'
import { useCan } from '../../../auth/useCan'
import { SettingsPage } from '../../../components/ui/Settings'

const LABEL = {
  on: 'Bật', min_conf: 'Độ tin cậy tối thiểu', second_opinion: 'Học máy cho ý kiến thứ hai', votes: 'Số lần hỏi LLM (tự nhất quán)',
  min_score: 'Điểm khớp tối thiểu', fewshot: 'Số ví dụ gửi kèm LLM', train: 'Dùng câu đã duyệt để huấn luyện lại',
  min_sim: 'Độ giống tối thiểu', low: 'Ngưỡng rủi ro thấp', high: 'Ngưỡng rủi ro cao', auto_approve_low: 'Tự duyệt thay đổi rủi ro thấp',
  high_needs_other: 'Rủi ro cao phải người khác duyệt', threshold: 'Ngưỡng', window: 'Cửa sổ gom (giây)',
  z: 'Ngưỡng độ lệch (z)', persist: 'Số lần lệch liên tiếp', fast_interval: 'Chu kỳ đo dày (giây)', boost_seconds: 'Thời gian đo dày (giây)',
  horizon_min: 'Dự báo trước (phút)', every: 'Quét mỗi (vòng)', mode: 'Chế độ', prob: 'Xác suất chuyển đường',
  when: 'Cách chuyển đường', lock: 'Khóa tự học lại (giữ mô hình hiện có)', guess: 'Hỏi thêm LLM khi bộ học máy chưa chắc',
}
const CHOICE = {
  rule: 'Luật (như cũ)', shadow: 'Chạy song song, chỉ ghi so sánh', ml: 'Học máy quyết định',
  flex: 'Linh hoạt: chưa chắc thì chờ thêm một lần đo', now: 'Chuyển ngay khi tới ngưỡng xác suất',
}
const STATE = {
  ready: ['badge-success', 'Đã nạp'], saved: ['', 'Đã lưu, chưa nạp'], training: ['badge-warning', 'Đang huấn luyện'],
  error: ['badge-danger', 'Lỗi'], none: ['', 'Chưa huấn luyện'],
}

// Một ô cài đặt của chức năng AI
function Setting({ code, k, rule, value, disabled, onChange }) {
  if (rule.kind === 'bool') {
    return (
      <label className="row">
        <input type="checkbox" checked={!!value} disabled={disabled} onChange={(e) => onChange(code, k, e.target.checked)} />
        {LABEL[k] ?? k}
      </label>
    )
  }
  if (rule.kind === 'choice') {
    return (
      <label className="row">
        {LABEL[k] ?? k}
        <select className="input" value={value} disabled={disabled} onChange={(e) => onChange(code, k, e.target.value)}>
          {rule.choices.map((c) => <option key={c} value={c}>{CHOICE[c] ?? c}</option>)}
        </select>
      </label>
    )
  }
  const step = Number.isInteger(rule.min) && Number.isInteger(rule.max) && Number.isInteger(rule.default) ? 1 : 0.05
  return (
    <label className="row">
      {LABEL[k] ?? k}
      <input className="input" type="number" min={rule.min} max={rule.max} step={step} value={value} disabled={disabled}
        onChange={(e) => onChange(code, k, e.target.value === '' ? '' : Number(e.target.value))} />
      <span className="muted small">({rule.min}–{rule.max})</span>
    </label>
  )
}

// Tình trạng mô hình học máy
function ModelInfo({ m }) {
  if (!m) return null
  const [cls, label] = STATE[m.state] ?? ['', m.state]
  const bits = []
  if (m.trained_at) bits.push(`huấn luyện ${fmtTime(m.trained_at * 1000)}`)
  const n = m.samples ?? m.sentences ?? m.pairs
  if (n) bits.push(`${n} mẫu`)
  const acc = m.holdout_accuracy ?? m.holdout_count_accuracy
  if (acc != null) bits.push(`đúng ${Math.round(acc * 1000) / 10}% trên phần giữ lại`)
  if (typeof m.seconds === 'number') bits.push(`${m.seconds} giây`)
  return (
    <div className="small">
      <span className={'badge ' + cls}>{label}</span> <span className="muted">{bits.join(' · ')}{m.error ? ` · ${m.error}` : ''}</span>
    </div>
  )
}

// Số liệu thêm của chức năng AI
function Extra({ code, x }) {
  if (!x) return null
  if (x.error) return <div className="small text-danger">{x.error}</div>
  const t = {
    SL06: () => `${x.total} câu phản hồi · ${x.accepted} giữ nguyên / ${x.edited} đã sửa · chờ xem ${x.by_status?.new ?? 0}`,
    BL01: () => `${x.choices} lần chọn đề xuất (học khi ≥ ${x.min_choices})`,
    BL02: () => `${x.entries} mục tri thức lỗi · ${x.unknown} lỗi chưa có trong kho`,
    SL03: () => (x.ml_ready ? `bộ học máy: ${x.ml_sentences} câu${x.ml_extra ? ` (+${x.ml_extra} câu phản hồi)` : ''}` : 'bộ học máy chưa nạp'),
    KT01: () => (x.model === 'bayes' ? `hệ số tiên nghiệm đã cập nhật bằng ${x.trained_on} thay đổi có kết quả (${x.failed_on ?? 0} lỗi)` : 'hệ số tiên nghiệm (chưa có thay đổi nào có kết quả)'),
  }[code]
  const s = t?.()
  return s ? <div className="small muted">{s}</div> : null
}

// Hàng đợi phản hồi bộ hiểu câu chờ duyệt
function FeedbackQueue({ canEdit }) {
  const [data, setData] = useState(null)
  const [status, setStatus] = useState('new')
  const load = () => getFeedback(status).then(setData).catch((e) => setData({ items: [], error: e.message }))
  useEffect(() => {
    load()
  }, [status]) // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (f, what) => {
    try {
      if (what === 'testset') await feedbackToTestset(f.id)
      else await setFeedbackStatus(f.id, what)
      toast(what === 'approved' ? 'Đã duyệt — câu sẽ dùng để học lần huấn luyện tới' : what === 'testset' ? 'Đã đưa vào tập kiểm tra' : 'Đã bỏ')
      load()
    } catch (e) {
      toast(e.message, 'error')
    }
  }

  return (
    <section className="card g-card">
      <header className="g-card-head group-head">
        <h2>Câu phản hồi chờ duyệt <span className="ai-tag">SL06</span></h2>
        <p>Câu người dùng gõ và intent cuối cùng đã lưu. Câu hệ thống hiểu sai lần đầu xếp trước (học chủ động). Chỉ câu được duyệt mới dùng để học.</p>
      </header>
      <div className="card-body">
        <div className="chips" style={{ marginBottom: 10 }}>
          {Object.entries(data?.labels ?? { new: 'Chưa xem', approved: 'Đã duyệt', rejected: 'Bỏ', testset: 'Tập kiểm tra' }).map(([k, l]) => (
            <button type="button" key={k} className={'chip' + (status === k ? ' on' : '')} onClick={() => setStatus(k)}>
              {l}{data?.stats?.by_status?.[k] != null ? ` (${data.stats.by_status[k]})` : ''}
            </button>
          ))}
        </div>
        {data?.error && <div className="msg msg-error">{data.error}</div>}
        {data && !data.items.length && <EmptyState title="Không có câu nào" hint="Câu được ghi khi người dùng lưu intent từ ô nhập câu." />}
        {data?.items?.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Câu gõ</th><th>Hệ thống hiểu lần đầu</th><th>Đã lưu</th><th>Nguồn</th><th /></tr></thead>
              <tbody>
                {data.items.map((f) => (
                  <tr key={f.id}>
                    <td>{f.text}<div className="muted small">{f.username} · {fmtTime(f.time * 1000)}</div></td>
                    <td className="small">
                      {f.origin_type ?? '—'}{f.parser ? ` (${f.parser}${f.confidence != null ? `, ${Math.round(f.confidence * 100)}%` : ''})` : ''}
                      {!f.accepted && <div><span className="badge badge-warning">Người dùng đã sửa</span></div>}
                    </td>
                    <td className="small">{f.final_text}<div className="muted">{f.final_type}</div></td>
                    <td className="small">{f.source}</td>
                    <td>
                      {canEdit && f.status === 'new' && (
                        <div className="page-actions">
                          <button type="button" className="btn btn-sm" onClick={() => act(f, 'approved')}>Duyệt</button>
                          <button type="button" className="btn btn-ghost btn-sm" onClick={() => act(f, 'testset')}>Vào tập kiểm tra</button>
                          <button type="button" className="btn btn-ghost btn-sm" onClick={() => act(f, 'rejected')}>Bỏ</button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  )
}

// Danh sách chức năng AI: bật tắt, cài đặt, tình trạng
function AiFeatures({ canEdit }) {
  const { user } = useAuth()
  const [data, setData] = useState(null)
  const [draft, setDraft] = useState({})
  const [busy, setBusy] = useState(false)
  const [filter, setFilter] = useState('')

  useEffect(() => {
    getAiFeatures().then(setData).catch((e) => setData({ error: e.message, features: [] }))
  }, [])

  const groups = useMemo(() => {
    const out = new Map()
    for (const f of data?.features ?? []) {
      const q = filter.trim().toLowerCase()
      if (q && !`${f.code} ${f.name} ${f.where} ${f.tech}`.toLowerCase().includes(q)) continue
      if (!out.has(f.group)) out.set(f.group, [])
      out.get(f.group).push(f)
    }
    return [...out.entries()]
  }, [data, filter])

  const change = (code, k, v) => setDraft((d) => ({ ...d, [code]: { ...(d[code] ?? {}), [k]: v } }))
  const dirty = Object.keys(draft).length > 0
  const save = async () => {
    setBusy(true)
    try {
      const r = await saveAiFeatures(draft)
      setData(r)
      setDraft({})
      refreshAiSettings(r.features)
      toast('Đã lưu cài đặt chức năng')
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy(false)
    }
  }

  if (!data) return <p className="muted">Đang tải...</p>
  const on = (data.features ?? []).filter((f) => (f.settings.on ?? true) !== false).length

  return (
    <>
      <section className="card g-card">
        <header className="g-card-head group-head">
          <h2>Tổng quan</h2>
        </header>
        <div className="card-body">
          {data.error && <div className="msg msg-error">{data.error}</div>}
          <dl className="kv">
            <dt>Chức năng</dt><dd>{data.features.length} chức năng · {on} đang bật</dd>
            <dt>Thư viện</dt>
            <dd>{Object.entries(data.libs ?? {}).map(([k, v]) => <span key={k} className={'badge ' + (v ? 'badge-success' : 'badge-danger')} style={{ marginRight: 6 }}>{k}</span>)}</dd>
            <dt>Dữ liệu đã thu</dt>
            <dd className="small">{Object.entries(data.data ?? {}).map(([k, v]) => `${k}: ${v}`).join(' · ')}</dd>
            <dt>Thư mục mô hình</dt><dd className="mono small">{data.ai_dir}</dd>
          </dl>
          <div className="page-actions mt">
            <input className="input" style={{ maxWidth: 280 }} placeholder="Tìm theo mã, tên, kỹ thuật..." value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Lọc chức năng" />
            {canEdit && <button type="button" className="btn" disabled={!dirty || busy} onClick={save}>{busy ? 'Đang lưu...' : 'Lưu thay đổi'}</button>}
            {dirty && <button type="button" className="btn btn-ghost" onClick={() => setDraft({})}>Bỏ thay đổi</button>}
          </div>
        </div>
      </section>

      {groups.map(([g, items]) => (
        <section key={g} className="card g-card">
          <header className="g-card-head group-head"><h2>{g}</h2></header>
          <div className="card-body ai-grid">
            {items.map((f) => (
              <div key={f.code} className="ai-feature">
                <h4><span className="ai-tag" style={{ marginLeft: 0, marginRight: 6 }}>{f.code}</span>{f.name}</h4>
                <div className="small muted">{f.where} · {f.tech}</div>
                {Object.entries(f.rules).map(([k, rule]) => (
                  <Setting key={k} code={f.code} k={k} rule={rule} disabled={!canEdit || (k === 'auto_approve_low' && user?.role !== 'super_admin')}
                    value={draft[f.code]?.[k] ?? f.settings[k] ?? rule.default} onChange={change} />
                ))}
                {!Object.keys(f.rules).length && <div className="small muted">Chạy bằng lệnh trong máy ảo (không có cài đặt trên website).</div>}
                <ModelInfo m={f.model} />
                <Extra code={f.code} x={f.extra} />
              </div>
            ))}
          </div>
        </section>
      ))}

      <FeedbackQueue canEdit={canEdit} />
    </>
  )
}

// Trang Chức năng hệ thống
export default function AiFeaturesPage() {
  const canEdit = useCan('settings.system')
  return (
    <SettingsPage>
      <AiFeatures canEdit={canEdit} />
    </SettingsPage>
  )
}
