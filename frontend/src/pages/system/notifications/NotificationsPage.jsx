import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { useCan } from '../../../auth/useCan'
import { ALERT_SEVERITY, getAlertRules, getChannels, getNotifyLog, saveAlertRules, saveChannels, testChannel } from '../../../api/nms'
import { fmtTime } from '../../../utils/format'
import { Card, SettingsPage } from '../../../components/ui/Settings'

const SEV = Object.entries(ALERT_SEVERITY).map(([k, v]) => [k, v.label])

// Ngưỡng cảnh báo
function RulesCard({ canEdit }) {
  const [rules, setRules] = useState(null)
  const [draft, setDraft] = useState({})
  const [error, setError] = useState('')
  useEffect(() => {
    getAlertRules().then((d) => setRules(d.rules), (e) => setError(e.message))
  }, [])
  const val = (r, k) => (draft[r.key]?.[k] ?? r[k])
  const set = (r, k, v) => setDraft((d) => ({ ...d, [r.key]: { ...d[r.key], [k]: v } }))
  const save = async () => {
    const changes = Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, {
      ...v, ...(v.value != null ? { value: Number(v.value) } : {}), ...(v.for != null ? { for: Number(v.for) } : {}),
    }]))
    try {
      setRules((await saveAlertRules(changes)).rules)
      setDraft({})
      toast('Đã lưu ngưỡng cảnh báo')
    } catch (e) {
      toast(e.message, 'error')
    }
  }
  return (
    <Card
      title="Ngưỡng cảnh báo"
      desc="Backend đánh giá mỗi 30 giây trên mạng đang chạy (kể cả khi không ai mở website). Vượt ngưỡng đủ số lần liên tiếp thì mở cảnh báo; về dưới ngưỡng (trễ 10%) đủ 3 lần đo liên tiếp (khoảng 90 giây) thì tự đóng, để cảnh báo không đóng / mở liên tục."
    >
      {error && <div className="msg msg-error" style={{ margin: '0 22px 12px' }}>{error}</div>}
      {rules && (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Bật</th><th>Điều kiện</th><th>Ngưỡng</th><th>Số lần liên tiếp</th><th>Mức độ</th></tr></thead>
            <tbody>
              {rules.map((r) => (
                <tr key={r.key}>
                  <td><input type="checkbox" aria-label={`Bật ${r.label}`} checked={val(r, 'on')} disabled={!canEdit} onChange={(e) => set(r, 'on', e.target.checked)} /></td>
                  <td>{r.label}</td>
                  <td className="nowrap">
                    <input className="input" style={{ width: 96 }} type="number" step="any" min={r.min} max={r.max} aria-label={`Ngưỡng ${r.label}`}
                      value={val(r, 'value')} disabled={!canEdit} onChange={(e) => set(r, 'value', e.target.value)} /> {r.unit}
                  </td>
                  <td><input className="input" style={{ width: 70 }} type="number" min="1" max="20" aria-label="Số lần liên tiếp" value={val(r, 'for')} disabled={!canEdit} onChange={(e) => set(r, 'for', e.target.value)} /></td>
                  <td>
                    <select className="input" aria-label="Mức độ" value={val(r, 'severity')} disabled={!canEdit} onChange={(e) => set(r, 'severity', e.target.value)}>
                      {SEV.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {canEdit && (
        <div className="g-matrix-foot">
          <span className="muted small">Liên kết / thiết bị mất, lệch cấu hình, SD-WAN, xung đột IP, thiết bị lạ luôn được cảnh báo (không cần ngưỡng).</span>
          <button type="button" className="btn" disabled={!Object.keys(draft).length} onClick={save}>Lưu ngưỡng</button>
        </div>
      )}
    </Card>
  )
}

const BLANK = {
  email: { host: '', port: 587, security: 'starttls', username: '', password: '', sender: '', to: '', to_assignee: true },
  webhook: { url: '', secret: '' },
  slack: { url: '' },
  discord: { url: '' },
}
const SECRET_HELP = { password: 'Mật khẩu SMTP (Gmail: mật khẩu ứng dụng)', token: 'Token bot (từ @BotFather)', url: 'URL webhook', secret: 'Khóa ký HMAC (tùy chọn)' }

// Ô nhập khóa bí mật, để trống là giữ giá trị cũ
function SecretInput({ id, field, cfg, onChange, disabled }) {
  const set = cfg[field + '_set']
  return (
    <span className="inline-fields">
      <input id={id} className="input" style={{ width: 300, maxWidth: '100%' }} type="password" autoComplete="new-password"
        placeholder={set ? `Giữ giá trị đã lưu (${cfg[field + '_hint']})` : SECRET_HELP[field]} value={cfg[field] || ''} disabled={disabled}
        onChange={(e) => onChange({ [field]: e.target.value, ['clear_' + field]: false })} />
    </span>
  )
}

// Hộp tạo / sửa kênh thông báo
function ChannelModal({ channel, kinds, onSave, onClose }) {
  const [ch, setCh] = useState(() => channel ?? { type: 'email', name: '', enabled: true, min_severity: 'warning', kinds: [], networks: [],
    events: { open: true, resolve: true, assign: true }, repeat_min: 0, config: { ...BLANK.email } })
  const [busy, setBusy] = useState('')
  const [result, setResult] = useState(null)
  const cfg = ch.config
  const setCfg = (patch) => setCh((c) => ({ ...c, config: { ...c.config, ...patch } }))
  const body = () => ({ ...ch, config: { ...cfg, ...(ch.type === 'email' && typeof cfg.to === 'string' ? { to: cfg.to.split(/[\s,;]+/).filter(Boolean) } : {}),
    ...(ch.type === 'email' ? { port: Number(cfg.port) } : {}) }, repeat_min: Number(ch.repeat_min) || 0 })
  const test = async () => {
    setBusy('test')
    setResult(null)
    try {
      setResult(await testChannel(body()))
    } catch (e) {
      setResult({ ok: false, detail: e.message })
    }
    setBusy('')
  }
  const toggleKind = (k) => setCh((c) => ({ ...c, kinds: c.kinds.includes(k) ? c.kinds.filter((x) => x !== k) : [...c.kinds, k] }))
  return (
    <Modal title={channel ? `Sửa kênh ${channel.name}` : 'Thêm kênh thông báo'} onClose={onClose} wide>
      <div className="modal-body">
        <div className="inline-fields">
          <div className="field" style={{ width: 200 }}>
            <label htmlFor="ch-type">Loại</label>
            <select id="ch-type" className="input" value={ch.type} disabled={!!channel}
              onChange={(e) => setCh((c) => ({ ...c, type: e.target.value, config: { ...BLANK[e.target.value] } }))}>
              <option value="email">Email (SMTP)</option>
              <option value="webhook">Webhook (JSON)</option>
              <option value="slack">Slack</option>
              <option value="discord">Discord</option>
            </select>
          </div>
          <div className="field" style={{ flex: 1 }}>
            <label htmlFor="ch-name">Tên kênh</label>
            <input id="ch-name" className="input" placeholder="vd. Email trực ca NOC" value={ch.name} onChange={(e) => setCh({ ...ch, name: e.target.value })} />
          </div>
        </div>
        {ch.type === 'email' && (
          <>
            <div className="inline-fields">
              <div className="field" style={{ flex: 1 }}><label htmlFor="ch-host">Máy chủ SMTP</label><input id="ch-host" className="input" placeholder="smtp.gmail.com" value={cfg.host} onChange={(e) => setCfg({ host: e.target.value })} /></div>
              <div className="field" style={{ width: 90 }}><label htmlFor="ch-port">Cổng</label><input id="ch-port" className="input" type="number" value={cfg.port} onChange={(e) => setCfg({ port: e.target.value })} /></div>
              <div className="field" style={{ width: 130 }}>
                <label htmlFor="ch-sec">Bảo mật</label>
                <select id="ch-sec" className="input" value={cfg.security} onChange={(e) => setCfg({ security: e.target.value })}>
                  <option value="starttls">STARTTLS</option><option value="ssl">SSL/TLS</option><option value="none">Không</option>
                </select>
              </div>
            </div>
            <div className="inline-fields">
              <div className="field" style={{ flex: 1 }}><label htmlFor="ch-user">Tài khoản SMTP</label><input id="ch-user" className="input" autoComplete="off" value={cfg.username} onChange={(e) => setCfg({ username: e.target.value })} /></div>
              <div className="field" style={{ flex: 1 }}><label htmlFor="ch-pw">Mật khẩu</label><SecretInput id="ch-pw" field="password" cfg={cfg} onChange={setCfg} /></div>
            </div>
            <div className="inline-fields">
              <div className="field" style={{ flex: 1 }}><label htmlFor="ch-from">Người gửi</label><input id="ch-from" className="input" placeholder="noc@congty.vn" value={cfg.sender} onChange={(e) => setCfg({ sender: e.target.value })} /></div>
              <div className="field" style={{ flex: 2 }}><label htmlFor="ch-to">Gửi tới (cách nhau bằng dấu phẩy)</label><input id="ch-to" className="input" value={Array.isArray(cfg.to) ? cfg.to.join(', ') : cfg.to} onChange={(e) => setCfg({ to: e.target.value })} /></div>
            </div>
            <label className="check"><input type="checkbox" checked={!!cfg.to_assignee} onChange={(e) => setCfg({ to_assignee: e.target.checked })} /> Gửi thêm cho người được giao xử lý cảnh báo (email trong tài khoản)</label>
          </>
        )}
        {['webhook', 'slack', 'discord'].includes(ch.type) && (
          <div className="inline-fields">
            <div className="field" style={{ flex: 2 }}><label htmlFor="ch-url">URL webhook</label><SecretInput id="ch-url" field="url" cfg={cfg} onChange={setCfg} /></div>
            {ch.type === 'webhook' && <div className="field" style={{ flex: 1 }}><label htmlFor="ch-secret">Khóa ký (HMAC-SHA256)</label><SecretInput id="ch-secret" field="secret" cfg={cfg} onChange={setCfg} /></div>}
          </div>
        )}
        {ch.type === 'webhook' && <p className="field-hint">Gửi JSON {'{event, alert, text}'}; có khóa ký thì kèm tiêu đề X-Netadmin-Signature: sha256=… để hệ thống nhận kiểm tra nguồn.</p>}
        <div className="inline-fields" style={{ marginTop: 8 }}>
          <div className="field" style={{ width: 170 }}>
            <label htmlFor="ch-sev">Mức tối thiểu</label>
            <select id="ch-sev" className="input" value={ch.min_severity} onChange={(e) => setCh({ ...ch, min_severity: e.target.value })}>
              {SEV.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
          </div>
          <div className="field" style={{ width: 190 }}>
            <label htmlFor="ch-rep">Nhắc lại nếu chưa xác nhận</label>
            <span className="inline-fields"><input id="ch-rep" className="input" style={{ width: 80 }} type="number" min="0" max="1440" value={ch.repeat_min} onChange={(e) => setCh({ ...ch, repeat_min: e.target.value })} /> phút</span>
          </div>
          <div className="field">
            <span className="field-label">Gửi khi</span>
            <span className="inline-fields">
              {[['open', 'Có cảnh báo mới'], ['assign', 'Được giao'], ['resolve', 'Sự cố hết']].map(([k, l]) => (
                <label key={k} className="check"><input type="checkbox" checked={ch.events[k]} onChange={(e) => setCh({ ...ch, events: { ...ch.events, [k]: e.target.checked } })} /> {l}</label>
              ))}
            </span>
          </div>
        </div>
        <details className="small">
          <summary>Chỉ gửi một số loại cảnh báo ({ch.kinds.length ? `${ch.kinds.length} loại` : 'mọi loại'})</summary>
          <div className="chips" style={{ marginTop: 6 }}>
            {Object.entries(kinds || {}).map(([k, l]) => (
              <button key={k} type="button" className={'chip' + (ch.kinds.includes(k) ? ' on' : '')} onClick={() => toggleKind(k)}>{l}</button>
            ))}
          </div>
        </details>
        <label className="check" style={{ marginTop: 8 }}><input type="checkbox" checked={ch.enabled} onChange={(e) => setCh({ ...ch, enabled: e.target.checked })} /> Bật kênh này</label>
        {result && <div className={'msg ' + (result.ok ? 'msg-success' : 'msg-error')} style={{ marginTop: 8 }}>{result.ok ? 'Đã gửi thử' : 'Gửi thử lỗi'}: {result.detail} ({result.ms ?? 0} ms)</div>}
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" disabled={!!busy} onClick={test}>{busy === 'test' ? 'Đang gửi...' : 'Gửi thử'}</button>
        <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
        <button type="button" className="btn" onClick={() => onSave(body())}>Lưu</button>
      </div>
    </Modal>
  )
}

// Danh sách kênh thông báo và lịch sử gửi
function ChannelsCard({ canEdit }) {
  const [data, setData] = useState(null)
  const [log, setLog] = useState([])
  const [editing, setEditing] = useState(null)
  const [confirm, setConfirm] = useState(null)
  const load = useCallback(() => {
    getChannels().then(setData, (e) => toast(e.message, 'error'))
    getNotifyLog(30).then((d) => setLog(d.items)).catch(() => {})
  }, [])
  useEffect(() => {
    load()
  }, [load])
  const persist = async (list) => {
    try {
      setData(await saveChannels(list))
      toast('Đã lưu kênh thông báo')
      setEditing(null)
      getNotifyLog(30).then((d) => setLog(d.items)).catch(() => {})
    } catch (e) {
      toast(e.message, 'error')
    }
  }
  const list = data?.channels ?? []
  return (
    <Card
      title="Kênh thông báo"
      desc="Gửi cảnh báo ra ngoài website: email, webhook (JSON) / Slack / Discord. Cảnh báo trong giờ bảo trì không gửi. Mật khẩu / token / URL bí mật không gửi về trình duyệt."
      action={canEdit && <button type="button" className="btn" onClick={() => setEditing('new')}><Icon name="plus" size={16} /> Thêm kênh</button>}
    >
      {list.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Kênh</th><th>Loại</th><th>Mức tối thiểu</th><th>Nhắc lại</th><th>Trạng thái</th><th /></tr></thead>
            <tbody>
              {list.map((c) => (
                <tr key={c.id}>
                  <td><b>{c.name}</b><div className="muted small mono">{c.type === 'email' ? (c.config.to || []).join(', ') : c.config.url_hint}</div></td>
                  <td>{c.type_label}</td>
                  <td>{SEV.find(([k]) => k === c.min_severity)?.[1]}</td>
                  <td>{c.repeat_min ? `${c.repeat_min} phút` : '—'}</td>
                  <td>{c.enabled ? <span className="badge badge-success">Bật</span> : <span className="badge">Tắt</span>}</td>
                  <td className="row-actions">
                    {canEdit && <button type="button" className="icon-btn" title="Sửa" aria-label={`Sửa ${c.name}`} onClick={() => setEditing(c)}><Icon name="edit" size={16} /></button>}
                    {canEdit && <button type="button" className="icon-btn danger" title="Xóa" aria-label={`Xóa ${c.name}`} onClick={() => setConfirm(c)}><Icon name="trash" size={16} /></button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="muted" style={{ padding: '0 22px 16px' }}>Chưa có kênh nào: cảnh báo chỉ hiện trên website.</p>}
      {log.length > 0 && (
        <details style={{ padding: '0 22px 16px' }} className="small">
          <summary>Lịch sử gửi gần đây ({log.length})</summary>
          <ul className="feed">
            {log.map((l) => (
              <li key={l.id}>
                <span className="feed-time">{fmtTime(l.time * 1000)}</span>
                <div className="feed-body">
                  <span className={'badge ' + (l.ok ? 'badge-success' : 'badge-danger')}>{l.ok ? 'Đã gửi' : 'Lỗi'}</span> {l.channel_name} · {l.event}
                  {l.alert_id ? ` · cảnh báo #${l.alert_id}` : ''}<div className="muted">{l.detail}</div>
                </div>
              </li>
            ))}
          </ul>
        </details>
      )}
      {editing && (
        <ChannelModal
          channel={editing === 'new' ? null : editing}
          kinds={data?.kinds}
          onClose={() => setEditing(null)}
          onSave={(ch) => persist(editing === 'new' ? [...list, ch] : list.map((c) => (c.id === ch.id ? ch : c)))}
        />
      )}
      {confirm && (
        <ConfirmModal title="Xóa kênh thông báo" message={`Xóa kênh ${confirm.name}?`} onConfirm={() => persist(list.filter((c) => c.id !== confirm.id))} onClose={() => setConfirm(null)} />
      )}
    </Card>
  )
}

// Ngưỡng, kênh thông báo và các liên kết xử lý cảnh báo
function AlertsNotify() {
  const canSystem = useCan('settings.system')
  return (
    <>
      <RulesCard canEdit={canSystem} />
      <ChannelsCard canEdit={canSystem} />
      <section className="card g-card">
        <header className="g-card-head"><h2>Xử lý cảnh báo</h2><p>Bảng cảnh báo tập trung trên máy chủ, lịch bảo trì, giám sát tuân thủ intent.</p></header>
        <Link className="g-row no-value clickable" to="/monitor/alerts">
          <span className="g-row-icon"><Icon name="alerts" size={18} /></span>
          <span className="g-row-main"><span className="g-row-label">Cảnh báo</span><span className="g-row-desc">Xác nhận, giao người xử lý, ghi chú, đóng; MTTA / MTTR</span></span>
          <span className="g-row-end"><Icon name="chevronRight" size={18} /></span>
        </Link>
        <Link className="g-row no-value clickable" to="/changes/maintenance">
          <span className="g-row-icon"><Icon name="settings" size={18} /></span>
          <span className="g-row-main"><span className="g-row-label">Lịch bảo trì</span><span className="g-row-desc">Trong giờ bảo trì: không gửi thông báo, tạm dừng tự khắc phục</span></span>
          <span className="g-row-end"><Icon name="chevronRight" size={18} /></span>
        </Link>
        <Link className="g-row no-value clickable" to="/policy/intents">
          <span className="g-row-icon"><Icon name="intents" size={18} /></span>
          <span className="g-row-main"><span className="g-row-label">Lệch cấu hình intent</span><span className="g-row-desc">Bật/tắt tự khắc phục, đối chiếu ngay — ở Intent & chính sách › Danh sách intent</span></span>
          <span className="g-row-end"><Icon name="chevronRight" size={18} /></span>
        </Link>
      </section>
    </>
  )
}

// Trang Thông báo
export default function NotificationsPage() {
  return (
    <SettingsPage lead="Ngưỡng cảnh báo, kênh thông báo email / webhook / Slack / Discord">
      <AlertsNotify />
    </SettingsPage>
  )
}
