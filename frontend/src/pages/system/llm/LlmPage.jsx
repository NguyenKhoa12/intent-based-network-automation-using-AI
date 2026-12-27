import { useEffect, useState } from 'react'
import { toast } from '../../../components/ui/toast'
import { useCan } from '../../../auth/useCan'
import { getNluSettings, listLlmModels, saveNluSettings, testLlm } from '../../../api/nlu'
import NluTestSet from './NluTestSet'
import { Card, Row, SettingsPage } from '../../../components/ui/Settings'

const GROUP_DESC = {
  local: 'Chạy trên máy của bạn (Ollama, LM Studio): không tốn phí, câu intent không đi ra ngoài.',
  api: 'Gọi API của nhà cung cấp: cần khóa API, tính phí theo lượt gọi. Câu intent và tên host / switch / LAN / site của mạng được gửi tới nhà cung cấp; không gửi mật khẩu hay cấu hình thiết bị.',
}
const URL_HELP = {
  local: 'Máy chủ có API kiểu OpenAI, tính từ máy chạy backend (máy ảo). Ollama: http://<IP>:11434/v1 · LM Studio: http://<IP>:1234/v1. Ollama trên Windows: dùng IP của Windows trong mạng máy ảo và đặt OLLAMA_HOST=0.0.0.0.',
  compatible: 'Địa chỉ API kiểu OpenAI của dịch vụ, vd. https://api.deepseek.com/v1, https://api.groq.com/openai/v1, https://openrouter.ai/api/v1.',
}

// Cài đặt LLM: nhà cung cấp, model, khóa API, thử
function AiSection() {
  const canSystem = useCan('settings.system')
  const [data, setData] = useState(null)
  const [loadError, setLoadError] = useState('')
  const [provider, setProvider] = useState('local')
  const [lastApi, setLastApi] = useState('openai')
  const [timeoutS, setTimeoutS] = useState(30)
  const [forms, setForms] = useState({})
  const [models, setModels] = useState({})
  const [busy, setBusy] = useState('')
  const [sample, setSample] = useState('Chặn h1 truy cập h3')
  const [result, setResult] = useState(null)

  const load = (raw) => {
    const d = { ...raw, stale: !Object.values(raw.providers).every((v) => v.group),
                providers: Object.fromEntries(Object.entries(raw.providers).map(([k, v]) => [k, { ...v, group: v.group || (k === 'local' ? 'local' : 'api') }])) }
    setData(d)
    setProvider(d.providers[d.provider] ? d.provider : 'local')
    const api = Object.keys(d.providers).filter((k) => d.providers[k].group === 'api')
    setLastApi(d.providers[d.provider]?.group === 'api' ? d.provider : api.find((k) => d.providers[k].key_set) || api[0] || 'openai')
    setTimeoutS(d.timeout)
    setForms(Object.fromEntries(Object.entries(d.providers).map(([k, v]) => [k, { base_url: v.base_url, model: v.model, api_key: '', clear_key: false }])))
  }
  useEffect(() => {
    getNluSettings().then(load).catch((e) => setLoadError(e.message))
  }, [])

  if (loadError) return <div className="msg msg-error">{loadError}</div>
  if (!data) return <p className="muted">Đang tải...</p>

  const p = data.providers[provider]
  const f = forms[provider]
  const pick = (k) => {
    if (!data.providers[k]) return
    setProvider(k)
    if (data.providers[k].group === 'api') setLastApi(k)
    setResult(null)
  }
  const setF = (patch) => setForms((all) => ({ ...all, [provider]: { ...all[provider], ...patch } }))
  const probe = () => ({ provider, base_url: f.base_url || null, model: f.model || null, api_key: f.api_key || null })
  let keyNote = p.needs_key ? 'Chưa có khóa' : 'Không bắt buộc'
  if (f.clear_key) keyNote = 'Khóa đã lưu sẽ bị xóa khi bấm Lưu'
  else if (p.key_set) keyNote = `Đang dùng ${p.key_hint} (${p.key_source === 'env' ? `biến môi trường ${p.env || ''}` : 'lưu trên backend'}) — nhập khóa mới để thay`

  const save = async (e) => {
    e.preventDefault()
    setBusy('save')
    try {
      const providers = Object.fromEntries(Object.entries(forms).map(([k, v]) => [k, {
        base_url: v.base_url,
        model: v.model,
        ...(v.api_key ? { api_key: v.api_key } : {}),
        ...(v.clear_key ? { clear_key: true } : {}),
      }]))
      load(await saveNluSettings({ provider, timeout: Number(timeoutS), providers }))
      toast('Đã lưu cài đặt LLM')
    } catch (err) {
      toast(err.message, 'error')
    }
    setBusy('')
  }
  const fetchModels = async () => {
    setBusy('models')
    try {
      const r = await listLlmModels(probe())
      setModels((m) => ({ ...m, [provider]: r.models }))
      toast(`Đã tải ${r.models.length} model`)
    } catch (err) {
      toast(err.message, 'error')
    }
    setBusy('')
  }
  const runTest = async () => {
    setBusy('test')
    setResult(null)
    try {
      setResult(await testLlm({ ...probe(), text: sample }))
    } catch (err) {
      setResult({ ok: false, error: err.message })
    }
    setBusy('')
  }

  return (
    <>
    <form onSubmit={save}>
      {data.stale && (
        <div className="msg msg-warning" style={{ marginBottom: 12 }}>Backend đang chạy code cũ (trước khi chỉ dùng LLM): khởi động lại dịch vụ <code>netlab-backend</code> trên máy ảo rồi tải lại trang.</div>
      )}
      <Card title="LLM dịch câu intent" desc="Câu intent của người quản trị được LLM dịch thành intent có cấu trúc (loại + tham số), rồi mới qua kiểm tra hợp lệ / xung đột / khả thi và phê duyệt. LLM lỗi thì báo lỗi kèm lý do, chưa tạo intent.">
        <Row
          stack
          icon="cpu"
          label="Loại LLM"
          desc={GROUP_DESC[p.group]}
          end={
            <select className="input" style={{ width: 'auto' }} aria-label="Loại LLM" value={p.group} disabled={!canSystem} onChange={(e) => pick(e.target.value === 'local' ? 'local' : lastApi)}>
              <option value="local">LLM cục bộ</option>
              <option value="api">LLM qua API</option>
            </select>
          }
        />
        {p.group === 'api' && (
          <Row
            stack
            icon="servers"
            label="Nhà cung cấp"
            desc="GPT, Gemini hoặc dịch vụ khác có API kiểu OpenAI (DeepSeek, Groq, OpenRouter...)."
            end={
              <select className="input" style={{ width: 'auto' }} aria-label="Nhà cung cấp LLM" value={provider} disabled={!canSystem} onChange={(e) => pick(e.target.value)}>
                {Object.entries(data.providers).filter(([, v]) => v.group === 'api').map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
            }
          />
        )}
        <Row
          stack
          icon="topology"
          label="Địa chỉ API"
          desc={URL_HELP[provider] || `Mặc định ${p.default_base_url}`}
          end={<input className="input" style={{ width: 340, maxWidth: '100%' }} aria-label="Địa chỉ API" placeholder={p.default_base_url || 'https://...'} value={f.base_url} disabled={!canSystem} onChange={(e) => setF({ base_url: e.target.value })} />}
        />
        <Row
          stack
          icon="key"
          label="Khóa API"
          desc={keyNote}
          end={
            <span className="inline-fields">
              <input className="input" style={{ width: 260, maxWidth: '100%' }} type="password" autoComplete="new-password" aria-label="Khóa API" placeholder={p.key_set ? 'Giữ khóa đang dùng' : 'Dán khóa API'} value={f.api_key} disabled={!canSystem} onChange={(e) => setF({ api_key: e.target.value, clear_key: false })} />
              {p.key_set && p.key_source === 'csdl' && (
                <button type="button" className="btn btn-ghost btn-danger" disabled={!canSystem} onClick={() => setF({ api_key: '', clear_key: true })}>Xóa khóa</button>
              )}
            </span>
          }
        />
        <Row
          stack
          icon="database"
          label="Model"
          desc="Bấm Tải danh sách để đọc các model nhà cung cấp đang có (cục bộ: model đã tải về máy)."
          end={
            <span className="inline-fields">
              <input className="input" style={{ width: 260, maxWidth: '100%' }} list="llm-models" aria-label="Model" placeholder="Tên model" value={f.model} disabled={!canSystem} onChange={(e) => setF({ model: e.target.value.trim() })} />
              <datalist id="llm-models">{(models[provider] || []).map((m) => <option key={m} value={m} />)}</datalist>
              <button type="button" className="btn btn-ghost" disabled={!canSystem || !!busy} onClick={fetchModels}>{busy === 'models' ? 'Đang tải...' : 'Tải danh sách'}</button>
            </span>
          }
        />
        <Row
          stack
          icon="refresh"
          label="Thời gian chờ"
          desc="Quá thời gian này thì báo lỗi (model cục bộ chạy trên CPU có thể cần lâu hơn)."
          end={<span className="inline-fields"><input className="input" style={{ width: 96 }} type="number" min="5" max="300" aria-label="Thời gian chờ (giây)" value={timeoutS} disabled={!canSystem} onChange={(e) => setTimeoutS(e.target.value)} /> giây</span>}
        />
        <Row
          stack
          icon="play"
          label="Thử một câu"
          desc="Dùng cấu hình đang nhập (chưa cần lưu); LLM cục bộ được gửi kèm ngữ cảnh mạng đang chạy như lúc phân tích intent thật. Không tạo intent, không đổi gì trên mạng."
          end={
            <span className="inline-fields">
              <input className="input" style={{ width: 280, maxWidth: '100%' }} aria-label="Câu thử" value={sample} onChange={(e) => setSample(e.target.value)} />
              <button type="button" className="btn btn-ghost" disabled={!canSystem || !!busy} onClick={runTest}>{busy === 'test' ? 'Đang hỏi...' : 'Thử'}</button>
            </span>
          }
        />
        {result && (
          <div style={{ padding: '0 22px 16px' }}>
            {!result.ok && <div className="msg msg-error">{result.error}</div>}
            {result.ok && !result.type && <div className="msg msg-warning">LLM trả lời được, nhưng câu cần hỏi lại: {result.message}</div>}
            {result.ok && result.type && (
              <div className="msg msg-success">
                Hiểu là <b>{result.summary}</b> ({result.type_label}) · {result.model} · {(result.ms / 1000).toFixed(1).replace('.', ',')} giây
                <pre className="small" style={{ margin: '6px 0 0', whiteSpace: 'pre-wrap' }}>{JSON.stringify(result.params)}</pre>
              </div>
            )}
          </div>
        )}
      </Card>
      {canSystem && (
        <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
          <button type="submit" className="btn" disabled={!!busy}>{busy === 'save' ? 'Đang lưu...' : 'Lưu cài đặt'}</button>
        </div>
      )}
    </form>
    <NluTestSet canEdit={canSystem} />
    </>
  )
}

// Trang LLM
export default function LlmPage() {
  return (
    <SettingsPage lead="Dịch câu intent bằng LLM: chạy cục bộ (Ollama, LM Studio) hoặc qua API (GPT, Gemini...)">
      <AiSection />
    </SettingsPage>
  )
}
