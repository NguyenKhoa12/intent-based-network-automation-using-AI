import { useEffect, useRef, useState } from 'react'
import Icon from '../ui/Icon'
import { toast } from '../ui/toast'
import { RISK, pct } from '../../api/ai'
import { getRateHint, suggestIntents } from '../../api/intents'
import { useAiSettings } from '../../api/useAiSettings'

// Nhãn chức năng AI
export const AiTag = ({ code }) => <span className="ai-tag" title={`Chức năng AI ${code}`}>AI · {code}</span>

// Gợi ý intent tiếp theo / hoàn thành câu
export function SuggestionChips({ network, text, onPick, disabled }) {
  const ai = useAiSettings()
  const [chips, setChips] = useState({ next: [], complete: [] })
  const dx03 = ai.on('DX03')

  useEffect(() => {
    if (!network || !dx03) return undefined
    let alive = true
    const t = setTimeout(() => {
      suggestIntents(network, text.trim())
        .then((d) => alive && setChips(d))
        .catch(() => alive && setChips({ next: [], complete: [] }))
    }, 300)
    return () => {
      alive = false
      clearTimeout(t)
    }
  }, [network, text, dx03])

  const items = text.trim() ? chips.complete : chips.next
  if (!items.length) return null
  return (
    <div className="intent-chips">
      <span className="muted small" title="DX03: chuỗi Markov trên loại intent đã tạo + câu mẫu của mạng">Gợi ý:</span>
      {items.map((s) => (
        <button type="button" key={s.text} className="chip" disabled={disabled} title={s.why || 'Điền câu vào ô nhập'}
          onClick={() => onPick(s.text, !!s.full, 'suggestion')}>{s.text}{!s.full && text.trim() === '' ? '…' : ''}</button>
      ))}
    </div>
  )
}

// Theo p95 lưu lượng thực tế của các host đã chọn — chỉ điền vào ô
export function RateHint({ network, hosts, onUse }) {
  const ai = useAiSettings()
  const [hint, setHint] = useState(null)
  const on = ai.on('DX02')
  const key = hosts.join(',')
  useEffect(() => {
    if (!network || !on || !key) return undefined
    let alive = true
    const t = setTimeout(() => {
      getRateHint(network, key.split(','))
        .then((d) => alive && setHint({ ...d, key }))
        .catch(() => alive && setHint(null))
    }, 400)
    return () => {
      alive = false
      clearTimeout(t)
    }
  }, [network, key, on])
  if (!on || !key || !hint || hint.key !== key) return null
  return (
    <p className="small full" style={{ margin: 0 }}>
      <AiTag code="DX02" />{' '}
      {hint.suggest ? (
        <>Gợi ý giới hạn <b>{hint.suggest} Mbps</b> — {hint.why} <button type="button" className="link-btn" onClick={() => onUse(String(hint.suggest))}>Dùng</button></>
      ) : (
        <span className="muted">{hint.why}</span>
      )}
    </p>
  )
}

const SpeechRec = typeof window !== 'undefined' ? window.SpeechRecognition || window.webkitSpeechRecognition : null
// Chuẩn hóa vài cách nhận dạng hay gặp của tên kỹ thuật: "hát 3" -> h3, "vi lan 10" -> VLAN 10, "mê ga bít" -> Mbps
function normalizeSpeech(t) {
  return t
    .replace(/\b(?:hát|hắt|hách|hạt|h)\s*(?:số\s*)?(\d{1,3})\b/gi, 'h$1')
    .replace(/\b(?:vi|vê|v)\s*-?\s*lan\b/gi, 'VLAN')
    .replace(/\bmê\s*ga\s*bít(?:\s*trên\s*giây)?\b/gi, 'Mbps')
    .replace(/\s+phẩy\s+/gi, ', ')
    .replace(/\s+/g, ' ')
    .trim()
}

// Nút nói để nhập câu bằng giọng nói
export function MicButton({ onText, disabled }) {
  const ai = useAiSettings()
  const [on, setOn] = useState(false)
  const rec = useRef(null)
  useEffect(() => () => rec.current?.abort?.(), [])
  if (!SpeechRec || !ai.on('SL09')) return null
  const start = () => {
    if (on) {
      rec.current?.stop()
      return
    }
    const r = new SpeechRec()
    r.lang = 'vi-VN'
    r.interimResults = true
    r.onresult = (ev) => onText(normalizeSpeech(Array.from(ev.results).map((x) => x[0].transcript).join('')))
    r.onerror = (ev) => toast(`Không nhận được giọng nói (${ev.error})`, 'error')
    r.onend = () => setOn(false)
    rec.current = r
    r.start()
    setOn(true)
  }
  return (
    <button type="button" className={'icon-btn' + (on ? ' mic-on' : '')} aria-pressed={on} disabled={disabled} onClick={start}
      title={'SL09 · Nói câu intent (tiếng Việt). Câu nhận được chỉ điền vào ô nhập, đọc lại rồi mới gửi. '
        + 'Lưu ý: Chrome gửi âm thanh tới dịch vụ nhận dạng của Google.'}>
      <Icon name="mic" size={16} />
    </button>
  )
}

// Chi tiết bộ hiểu câu: độ tin cậy, ý kiến thứ hai
export function NluDetails({ nlu }) {
  if (!nlu) return null
  const so = nlu.second_opinion
  return (
    <>
      {nlu.confidence != null && nlu.parser === 'llm' && (
        <>
          <dt>Độ tin cậy <AiTag code="SL03" /></dt>
          <dd>
            {pct(nlu.confidence)}
            {nlu.votes && <span className="small muted"> · LLM đồng ý {nlu.votes.agree}/{nlu.votes.k} lần</span>}
            {so && <span className="small muted"> · học máy {so.agree ? 'hiểu giống' : so.type ? 'hiểu khác' : 'coi là ngoài phạm vi'}</span>}
          </dd>
        </>
      )}
      {nlu.normalized && (
        <>
          <dt>Chuẩn hóa câu <AiTag code="SL08" /></dt>
          <dd className="small">Gửi LLM: "{nlu.normalized.text}" ({nlu.normalized.changes.map((c) => `${c.from} → ${c.to}`).join(', ')})</dd>
        </>
      )}
      {nlu.screen && (
        <>
          <dt>Bộ lọc <AiTag code="SL01" /></dt>
          <dd className="small">{nlu.screen.label_text} ({pct(nlu.screen.confidence)}, {nlu.screen.ms} ms) — đã cho qua</dd>
        </>
      )}
      {nlu.examples > 0 && (
        <>
          <dt>Ví dụ đã học <AiTag code="SL06" /></dt>
          <dd className="small">{nlu.examples} câu gần giống người quản trị đã xác nhận được gửi kèm làm ví dụ cho LLM</dd>
        </>
      )}
    </>
  )
}

const FALLBACK_TITLE = 'Đang dùng bộ dự phòng (học máy), không phải LLM'

// Báo rõ câu này do bộ dự phòng đọc vì không dùng được LLM
export function FallbackNote({ nlu }) {
  if (!nlu?.fallback) return null
  return (
    <div className="msg msg-warning" role="alert" style={{ marginBottom: 8 }}>
      <b>{FALLBACK_TITLE}</b>{nlu.llm_error ? `. Lý do: ${nlu.llm_error}` : ''}
    </div>
  )
}

// Danh sách điểm phải xác nhận và ô tick
export function ConfirmList({ items, confirmed, setConfirmed, disabled }) {
  if (!items?.length) return null
  const code = items.some((c) => c.kind === 'linked') ? 'SL05' : items.some((c) => c.kind !== 'critical' && c.kind !== 'fallback' && c.kind !== 'file') ? 'SL04' : ''
  return (
    <div className="msg msg-warning" role="alert" style={{ margin: '8px 0' }}>
      <b>{items.some((c) => c.kind === 'fallback') ? `${FALLBACK_TITLE}. Cần xác nhận trước khi lưu` : 'Cần xác nhận trước khi lưu'}</b> {code && <AiTag code={code} />}
      <ul style={{ margin: '4px 0 6px', paddingLeft: 18 }}>{items.map((c) => <li key={c.text}>{c.text}</li>)}</ul>
      <label className="small">
        <input type="checkbox" checked={!!confirmed} disabled={disabled} onChange={(e) => setConfirmed(e.target.checked)} /> Tôi đã đọc, hệ thống hiểu đúng ý tôi
      </label>
    </div>
  )
}

// Khối kiểm tra trước khi áp dụng: kiểm tra ngược, rủi ro, dự đoán ảnh hưởng
export function ReviewBlock({ preview, confirmed, setConfirmed }) {
  const bc = preview.backcheck
  const risk = preview.risk
  const pred = preview.predictions?.items ?? []
  return (
    <>
      {(bc || risk || pred.length > 0) && (
        <dl className="kv" style={{ marginBottom: 12 }}>
          {bc && (
            <>
              <dt>Hệ thống hiểu là <AiTag code="SL04" /></dt>
              <dd>"{bc.canonical}" <span className="small muted">· khớp nghĩa {bc.score != null ? pct(bc.score) : '—'}</span></dd>
            </>
          )}
          {risk && (
            <>
              <dt>Rủi ro dự kiến <AiTag code="KT01" /></dt>
              <dd>
                <span className={'badge ' + (RISK[risk.level]?.badge ?? '')}>{RISK[risk.level]?.label ?? risk.level}</span>{' '}
                <span className="small muted">{pct(risk.score)}{risk.interval && ` (90 %: ${pct(risk.interval[0])}–${pct(risk.interval[1])})`} · {risk.reasons.join('; ')}{risk.model === 'prior' ? ' (hệ số tiên nghiệm — chưa có thay đổi nào có kết quả để học)' : ''}</span>
              </dd>
            </>
          )}
          {pred.length > 0 && (
            <>
              <dt>Dự đoán <AiTag code="CD02" /></dt>
              <dd className="small">{pred.map((p) => <div key={p.text} className={p.ok === false ? 'text-warn' : ''}>{p.text}</div>)}</dd>
            </>
          )}
        </dl>
      )}
      <ConfirmList items={preview.confirm} confirmed={confirmed} setConfirmed={setConfirmed} />
    </>
  )
}
