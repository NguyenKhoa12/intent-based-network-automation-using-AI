import { useEffect, useState } from 'react'
import { getSlaHint } from '../../api/sdwan'
import { APP_LABELS, groupOf, PEER_SCOPES, WAN_LABELS } from '../../utils/sdwan'

const SLA_FIELDS = [['latency', 'Độ trễ', 'ms'], ['jitter', 'Jitter', 'ms'], ['loss', 'Mất gói', '%']]
// Số thập phân dùng dấu phẩy
const num = (v) => String(v).replace('.', ',')

// Các lần đo không đem tính ngưỡng gợi ý (lúc giả lập kém, lúc mất kết nối), dạng " (bỏ ...)"
function skippedText(hint) {
  const parts = [
    hint.impaired ? `${hint.impaired.toLocaleString('vi-VN')} lần đo lúc đường đang giả lập kém` : null,
    hint.down ? `${hint.down.toLocaleString('vi-VN')} lần đo lúc đường mất kết nối` : null,
  ].filter(Boolean)
  return parts.length ? ` (bỏ ${parts.join(', ')})` : ''
}

// Gợi ý ngưỡng SLA của mạng network cho lựa chọn hiện tại (hỏi lại 0,3 giây sau lần đổi cuối)
function useSlaHint(network, f) {
  const [hint, setHint] = useState(null)
  const { app, site, peer, preferred, fallback } = f
  const balance = f.mode === 'balance' ? groupOf(f).slice(1).join(',') : ''
  useEffect(() => {
    if (!network) return undefined
    let gone = false
    const t = setTimeout(() => {
      getSlaHint({ network, app, site, peer, preferred, fallback, balance })
        .then((h) => { if (!gone) setHint(h) })
        .catch(() => { if (!gone) setHint(null) })
    }, 300)
    return () => { gone = true; clearTimeout(t) }
  }, [network, app, site, peer, preferred, fallback, balance])
  return network ? hint : null
}

// Form intent SD-WAN: ứng dụng, phạm vi, đường ưu tiên, chia tải, SLA
export function SdwanForm({ value: f, onChange, sites, allSites = sites, hub, apps, network, idPrefix = 'sd' }) {
  const set = (k) => (e) => onChange({ ...f, [k]: e.target.value })
  const group = groupOf(f)
  const toggleMember = (w) => {
    const next = Object.keys(WAN_LABELS).filter((x) => (x === w ? !group.includes(w) : group.includes(x)))
    if (!next.length) return
    onChange({ ...f, preferred: next[0], balance: next.slice(1), fallback: next.includes(f.fallback) ? '' : f.fallback })
  }
  const setMode = (e) => {
    const mode = e.target.value
    const extra = Object.keys(WAN_LABELS).filter((w) => w !== f.preferred && w !== f.fallback).slice(0, 1)
    onChange(mode === 'balance' ? { ...f, mode, balance: f.balance?.length ? f.balance : extra } : { ...f, mode, balance: [] })
  }
  const peers = allSites.filter((s) => s !== hub && s !== f.site)
  const sla = apps?.[f.app]?.sla
  const id = (k) => `${idPrefix}-${k}`
  const hint = useSlaHint(network, f)
  const v = hint?.available ? hint.values : null
  const fillHint = () => onChange({ ...f, latency: String(v.latency), jitter: String(v.jitter), loss: String(v.loss) })
  const fieldHint = (k, unit) => (v ? <span className="field-hint" title={hint.why[k]}>Gợi ý theo số đo: ≤ {num(v[k])} {unit}</span> : null)
  return (
    <div className="form-grid">
      <div className="field">
        <label htmlFor={id('app')}>Ứng dụng</label>
        <select id={id('app')} className="input" value={f.app} onChange={set('app')}>
          {Object.entries(APP_LABELS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
        {apps?.[f.app] && <span className="field-hint">Nhận theo: {apps[f.app].match}</span>}
      </div>
      <div className="field">
        <label htmlFor={id('site')}>Chi nhánh</label>
        <select id={id('site')} className="input" value={f.site} onChange={(e) => onChange({ ...f, site: e.target.value, peer: f.peer === e.target.value ? '' : f.peer })}>
          <option value="">Mọi chi nhánh</option>
          {sites.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </div>
      <div className="field">
        <label htmlFor={id('peer')}>Với</label>
        <select id={id('peer')} className="input" value={f.peer ?? ''} onChange={set('peer')}>
          <option value="">{hub ? `Trụ sở (${hub})` : 'Trụ sở'}</option>
          {peers.map((s) => <option key={s} value={s}>{s} (đi thẳng giữa hai site)</option>)}
          {Object.entries(PEER_SCOPES).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
        <span className="field-hint">Áp cho lưu lượng hai chiều giữa hai đầu; hai chi nhánh đi thẳng qua nhà mạng chung, không vòng về trụ sở.</span>
      </div>
      <div className="field">
        <label htmlFor={id('mode')}>Cách đi</label>
        <select id={id('mode')} className="input" value={f.mode ?? 'single'} onChange={setMode}>
          <option value="single">Một đường ưu tiên</option>
          <option value="balance">Chia tải trên nhiều đường</option>
        </select>
        {f.mode === 'balance' && <span className="field-hint">Mọi đường đạt SLA trong nhóm cùng mang lưu lượng, chia theo luồng, theo tỉ lệ băng thông; đường không đạt SLA bị rút khỏi nhóm.</span>}
      </div>
      {f.mode === 'balance' ? (
        <fieldset className="field">
          <legend>Nhóm chia tải</legend>
          <div className="check-row">
            {Object.entries(WAN_LABELS).map(([k, label]) => (
              <label key={k} className="check">
                <input type="checkbox" checked={group.includes(k)} onChange={() => toggleMember(k)} /> {label}
              </label>
            ))}
          </div>
          {group.length < 2 && <span className="field-hint">Chọn ít nhất hai đường.</span>}
        </fieldset>
      ) : (
        <div className="field">
          <label htmlFor={id('pref')}>Đường ưu tiên</label>
          <select id={id('pref')} className="input" value={f.preferred} onChange={(e) => onChange({ ...f, preferred: e.target.value, fallback: f.fallback === e.target.value ? '' : f.fallback })}>
            {Object.entries(WAN_LABELS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </div>
      )}
      <div className="field">
        <label htmlFor={id('fb')}>Đường dự phòng</label>
        <select id={id('fb')} className="input" value={f.fallback} onChange={set('fallback')}>
          <option value="">Tự chọn đường tốt nhất còn lại</option>
          {Object.entries(WAN_LABELS).filter(([k]) => !(f.mode === 'balance' ? group : [f.preferred]).includes(k)).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
      </div>
      <div className="field">
        <label htmlFor={id('lat')}>SLA: độ trễ tối đa (ms, RTT)</label>
        <input id={id('lat')} className="input" type="number" min="1" max="5000" value={f.latency} onChange={set('latency')} placeholder={sla ? `mặc định ${sla.latency}` : ''} />
        {fieldHint('latency', 'ms')}
      </div>
      <div className="field">
        <label htmlFor={id('jit')}>SLA: jitter tối đa (ms)</label>
        <input id={id('jit')} className="input" type="number" min="0" max="2000" value={f.jitter} onChange={set('jitter')} placeholder={sla ? `mặc định ${sla.jitter}` : ''} />
        {fieldHint('jitter', 'ms')}
      </div>
      <div className="field">
        <label htmlFor={id('loss')}>SLA: mất gói tối đa (%)</label>
        <input id={id('loss')} className="input" type="number" min="0" max="100" step="0.1" value={f.loss} onChange={set('loss')} placeholder={sla ? `mặc định ${sla.loss}` : ''} />
        {fieldHint('loss', '%')}
      </div>
      {hint && (
        <div className="field full">
          <div className="hint-box" role="note">
            {v ? (
              <>
                <div className="hint-row">
                  <span>
                    <b>Ngưỡng SLA gợi ý theo số đo:</b> trễ ≤ {num(v.latency)} ms, jitter ≤ {num(v.jitter)} ms, mất gói ≤ {num(v.loss)}%
                  </span>
                  <button type="button" className="btn btn-ghost btn-sm" onClick={fillHint}>Dùng gợi ý</button>
                </div>
                <div className="small muted">
                  Từ {hint.samples.toLocaleString('vi-VN')} lần đo lúc đường bình thường{skippedText(hint)}. {hint.note}
                </div>
                <details>
                  <summary className="small">Cách tính</summary>
                  <ul className="small muted">
                    {SLA_FIELDS.map(([k, label]) => <li key={k}>{label}: {hint.why[k]}</li>)}
                    <li>Ngưỡng cao hơn p95 của cả đường ưu tiên lẫn đường dự phòng 20% để đường ưu tiên lúc bình thường không bị coi là vi phạm, và đường dự phòng đạt SLA khi phải chuyển sang.</li>
                    <li>Lần đo lúc đường mất kết nối không đem tính: khi đó vòng SD-WAN luôn chuyển đường, ngưỡng đặt bao nhiêu cũng vậy.</li>
                  </ul>
                </details>
              </>
            ) : (
              <span className="small muted">Chưa gợi ý được ngưỡng SLA: {hint.reason}</span>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
