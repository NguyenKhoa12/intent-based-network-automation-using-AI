import { useCallback, useEffect, useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import TrendChart from '../../../components/ui/TrendChart'
import HealthAi from './HealthAi'
import { toast } from '../../../components/ui/toast'
import { useCan } from '../../../auth/useCan'
import { getHealth, measureHealth } from '../../../api/health'
import { fmtNum, fmtTime, networkTitle } from '../../../utils/format'
import { useScope } from '../../../data/scope'
import { HEALTH_LABELS } from '../../../utils/sites'

const POLL = 15000
const RANGES = [
  { minutes: 60, label: '1 giờ' },
  { minutes: 360, label: '6 giờ' },
  { minutes: 1440, label: '24 giờ' },
]
const STATUS = {
  good: { label: 'Tốt', badge: 'badge-success', icon: 'check' },
  warn: { label: 'Cần chú ý', badge: 'badge-warning', icon: 'alertTriangle' },
  bad: { label: 'Kém', badge: 'badge-danger', icon: 'x' },
  na: { label: 'Chưa đo được', badge: '', icon: 'pulse' },
}
const SCORE_TICKS = [
  { v: 0, label: '0' },
  { v: 50, label: '50' },
  { v: 80, label: '80' },
  { v: 100, label: '100' },
]

// Nhãn trạng thái tiêu chí sức khỏe
function StatusBadge({ status }) {
  const s = STATUS[status] ?? STATUS.na
  return (
    <span className={'badge health-badge ' + s.badge}>
      <Icon name={s.icon} size={13} /> {s.label}
    </span>
  )
}

// Vòng điểm chung: phần tô theo trạng thái, phần còn lại là rãnh nhạt cùng màu
function ScoreRing({ score, status }) {
  const r = 52
  const c = 2 * Math.PI * r
  const frac = score == null ? 0 : Math.max(0, Math.min(100, score)) / 100
  return (
    <div className={'score-ring status-' + (status ?? 'na')} role="img" aria-label={score == null ? 'Chưa có điểm' : `Điểm sức khỏe ${fmtNum(score)} trên 100`}>
      <svg width="128" height="128" viewBox="0 0 128 128" aria-hidden="true">
        <circle className="ring-track" cx="64" cy="64" r={r} />
        <circle className="ring-fill" cx="64" cy="64" r={r} strokeDasharray={`${c * frac} ${c}`} transform="rotate(-90 64 64)" />
      </svg>
      <div className="ring-text">
        <b>{score == null ? '—' : Math.round(score)}</b>
        <span>/100</span>
      </div>
    </div>
  )
}

// Điểm theo chi nhánh của lần đo gần nhất: mỗi dòng một chi nhánh, mỗi cột một tiêu chí tính được theo chi nhánh
function SiteHealth({ sites, criteria: all }) {
  const scope = useScope()
  const criteria = all.filter((c) => c.site !== false)
  const info = Object.fromEntries((scope.data?.sites ?? []).map((x) => [x.code, x]))
  const codes = Object.keys(sites).filter((c) => !scope.allowed || scope.allowed.includes(c))
  const rank = (c) => (c === scope.code ? -1 : (scope.data?.sites ?? []).findIndex((x) => x.code === c))
  codes.sort((a, b) => rank(a) - rank(b))
  if (!codes.length) return null
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Theo chi nhánh</h2>
          <p>Cùng ngưỡng, chỉ tính thiết bị, liên kết (kể cả đường WAN), cặp đo, switch, intent và đường SD-WAN của chi nhánh · CPU / RAM là của cả máy chạy mạng nên không chia theo chi nhánh</p>
        </div>
      </div>
      <div className="table-wrap">
        <table className="table health-sites">
          <thead>
            <tr>
              <th>Chi nhánh</th><th>Điểm</th>
              {criteria.map((c) => <th key={c.key} title={c.how}>{HEALTH_LABELS[c.key]?.[0] ?? c.label}</th>)}
            </tr>
          </thead>
          <tbody>
            {codes.map((code) => {
              const x = sites[code]
              const by = Object.fromEntries((x.criteria ?? []).map((i) => [i.key, i]))
              return (
                <tr key={code} className={code === scope.code ? 'is-selected' : undefined}>
                  <td className="nowrap"><b>{code}</b>{info[code] && <div className="muted small">{info[code].city || info[code].name}</div>}</td>
                  <td className="num"><StatusBadge status={x.status} /> <b className="num">{x.score != null ? Math.round(x.score) : '—'}</b></td>
                  {criteria.map((c) => {
                    const it = by[c.key]
                    const cls = { good: 'text-ok', warn: 'text-warn', bad: 'text-danger' }[it?.status] ?? 'muted'
                    return (
                      <td key={c.key} className={'num small ' + cls} title={it?.detail}>
                        {it?.value != null ? `${fmtNum(it.value)} ${c.unit}` : '—'}
                      </td>
                    )
                  })}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// Chuỗi ngưỡng tốt / kém của tiêu chí
function threshold(c) {
  const [lo, hi] = c.better === 'high' ? ['≥', '≤'] : ['≤', '≥']
  return `Tốt ${lo} ${fmtNum(c.good)} ${c.unit} · Kém ${hi} ${fmtNum(c.bad)} ${c.unit}`
}

// Thẻ một tiêu chí sức khỏe kèm biểu đồ
function CriterionCard({ def, item, history, from, to, band, flag }) {
  const status = item?.status ?? 'na'
  const points = history.map((p) => ({ t: p.time * 1000, v: p.values?.[def.key] ?? null }))
  return (
    <div className="card health-card">
      <div className="health-card-head">
        <span className="health-card-label" title={def.how}>{def.label}</span>
        <StatusBadge status={status} />
      </div>
      <div className="health-value">
        {fmtNum(item?.value)}
        {item?.value != null && <span className="health-unit">{def.unit}</span>}
      </div>
      <div className={'meter status-' + status} title={item?.score != null ? `${fmtNum(item.score)} điểm` : undefined}>
        <div className="meter-fill" style={{ width: `${item?.score ?? 0}%` }} />
      </div>
      {points.some((p) => p.v != null) && (
        <TrendChart compact points={points} from={from} to={to} height={44} fmt={fmtNum} unit={def.unit} label={def.label} band={band} />
      )}
      {flag && (
        <span className="ai-flag" title={`AI (GS01): lệch ${flag.z} độ lệch chuẩn so với mức bình thường đã học, ${flag.streak} lần liên tiếp`}>
          <Icon name="alertTriangle" size={12} /> Bất thường: bình thường ≈ {fmtNum(flag.mean)} {def.unit}
        </span>
      )}
      <p className="health-detail">{item?.detail ?? 'Chưa có lần đo nào'}</p>
      <p className="health-thresh" title={def.how}>{threshold(def)}</p>
    </div>
  )
}

// Trang Sức khỏe mạng
export default function HealthPage() {
  const canMeasure = useCan('network.control')
  const [minutes, setMinutes] = useState(60)
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      setData(await getHealth(minutes))
      setError(null)
    } catch (e) {
      setError(e.message)
    }
  }, [minutes])

  useEffect(() => {
    let alive = true
    const tick = () => alive && load()
    tick()
    const id = setInterval(tick, POLL)
    return () => {
      alive = false
      clearInterval(id)
    }
  }, [load])

  const measure = async () => {
    setBusy(true)
    try {
      const s = await measureHealth()
      toast(s.score != null ? `Đã đo: ${fmtNum(s.score)}/100 điểm` : 'Đã đo, nhưng chưa tiêu chí nào chấm được điểm')
      await load()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy(false)
    }
  }

  if (error && !data) return <div className="page"><div className="card"><EmptyState title="Không tải được dữ liệu sức khỏe mạng" hint={error} /></div></div>
  if (!data) return <div className="page"><div className="card"><EmptyState title="Đang tải…" /></div></div>
  if (!data.running) {
    return (
      <div className="page">
        <div className="card">
          <EmptyState title="Chưa có mạng đang chạy" hint={data.reason || 'netlab-agent đang dựng mạng hoặc dựng lỗi (xem Hệ thống › Mạng mô phỏng); mạng chạy thì hệ thống tự đo sức khỏe mỗi 30 giây'} />
        </div>
      </div>
    )
  }

  const cur = data.current
  const byKey = Object.fromEntries((cur?.criteria ?? []).map((i) => [i.key, i]))
  const history = data.history ?? []
  const to = data.now * 1000
  const from = to - data.minutes * 60 * 1000
  const groups = [...new Set(data.criteria.map((c) => c.group))]
  const issues = data.criteria.filter((c) => ['bad', 'warn'].includes(byKey[c.key]?.status)).sort((a, b) => byKey[a.key].score - byKey[b.key].score)
  const measured = (cur?.criteria ?? []).filter((i) => i.score != null).length

  return (
    <div className="page">
      <div className="card health-hero">
        <ScoreRing score={cur?.score} status={cur?.status} />
        <div className="health-hero-body">
          <div className="health-hero-title">
            <h2>Sức khỏe {networkTitle(data.network_label, false)}</h2>
            {cur && <StatusBadge status={cur.status} />}
          </div>
          {cur ? (
            <>
              <p className="muted small">
                Đo lúc {fmtTime(cur.time * 1000)} · {measured}/{data.criteria.length} tiêu chí đo được · tự đo mỗi {data.interval} giây,
                ping {data.probes} gói mỗi cặp host mẫu
              </p>
              {issues.length ? (
                <p className="health-issues">
                  Cần xem: {issues.map((c) => `${c.label} (${STATUS[byKey[c.key].status].label.toLowerCase()})`).join(' · ')}
                </p>
              ) : (
                measured > 0 && <p className="health-issues ok">Mọi tiêu chí đo được đều ở mức tốt.</p>
              )}
              {cur.error && <p className="health-issues">Đo chủ động lỗi: {cur.error}</p>}
            </>
          ) : (
            <p className="muted small">Chưa có lần đo nào trên lần chạy mạng này. Vòng tự động đo sau tối đa {data.interval} giây, hoặc bấm Đo ngay.</p>
          )}
        </div>
        {canMeasure && (
          <button type="button" className="btn" onClick={measure} disabled={busy}>
            <Icon name="refresh" size={16} /> {busy ? 'Đang đo…' : 'Đo ngay'}
          </button>
        )}
      </div>

      {cur?.sites && Object.keys(cur.sites).length > 0 && <SiteHealth sites={cur.sites} criteria={data.criteria} />}

      <div className="card">
        <div className="card-head">
          <div>
            <h2>Xu hướng điểm sức khỏe</h2>
            <p>Điểm chung 0–100 · từ 80 trở lên là Tốt, dưới 50 là Kém</p>
          </div>
          <div className="chips" role="group" aria-label="Khoảng thời gian">
            {RANGES.map((r) => (
              <button type="button" key={r.minutes} className={'chip' + (minutes === r.minutes ? ' on' : '')} aria-pressed={minutes === r.minutes} onClick={() => setMinutes(r.minutes)}>
                {r.label}
              </button>
            ))}
          </div>
        </div>
        <div className="card-body">
          {history.length ? (
            <>
              <TrendChart points={history.map((p) => ({ t: p.time * 1000, v: p.score }))} from={from} to={to} yMin={0} yMax={100} ticks={SCORE_TICKS} height={200} fmt={fmtNum} unit="điểm" label="Điểm sức khỏe" />
              <details className="health-table-view">
                <summary>Xem dạng bảng</summary>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Thời điểm</th>
                        <th>Điểm</th>
                        {data.criteria.map((c) => <th key={c.key}>{c.label} ({c.unit})</th>)}
                      </tr>
                    </thead>
                    <tbody>
                      {[...history].reverse().slice(0, 60).map((p) => (
                        <tr key={p.time}>
                          <td>{fmtTime(p.time * 1000)}</td>
                          <td className="num">{fmtNum(p.score)}</td>
                          {data.criteria.map((c) => <td key={c.key} className="num">{fmtNum(p.values?.[c.key])}</td>)}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
            </>
          ) : (
            <EmptyState title="Chưa có lịch sử" hint="Lịch sử được lưu sau mỗi lần đo (giữ 24 giờ)." />
          )}
        </div>
      </div>

      {groups.map((g) => (
        <section key={g} className="health-group">
          <h3>{g}</h3>
          <div className="health-grid">
            {data.criteria.filter((c) => c.group === g).map((c) => (
              <CriterionCard key={c.key} def={c} item={byKey[c.key]} history={history} from={from} to={to}
                band={data.ai?.bands?.[c.key]} flag={(cur?.anomaly?.flags ?? []).find((f) => f.key === c.key)} />
            ))}
          </div>
        </section>
      ))}

      <HealthAi cur={cur} ai={data.ai} canScan={canMeasure} onScanned={load} />

      {cur && (
        <div className="grid-2">
          <div className="card">
            <div className="card-head"><div><h2>Cặp host đo chủ động</h2><p>Chỉ đo cặp đáng ra phải liên lạc được theo intent đang áp dụng</p></div></div>
            {cur.pairs?.length ? (
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Cặp host</th><th>RTT (ms)</th><th>Jitter (ms)</th><th>Mất gói</th><th title="Chất lượng thoại ước tính (1–5)">MOS</th></tr></thead>
                  <tbody>
                    {cur.pairs.map((p) => (
                      <tr key={p.src + p.dst}>
                        <td><span className={'dot ' + (p.received === 0 ? 'dot-down' : p.loss > 0 ? 'dot-warn' : 'dot-up')} /> {p.src} → {p.dst}</td>
                        <td className="num">{fmtNum(p.latency)}</td>
                        <td className="num">{fmtNum(p.jitter)}</td>
                        <td className="num">{fmtNum(p.loss)} %</td>
                        <td className="num">{fmtNum(p.mos)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <EmptyState title="Chưa đo cặp host nào" hint={byKey.latency?.detail} />
            )}
          </div>
          <div className="card">
            <div className="card-head"><div><h2>Liên kết</h2><p>Bận nhất trước · % dùng chỉ tính cho liên kết có khai báo băng thông (đường WAN)</p></div></div>
            {cur.links?.length ? (
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Liên kết</th><th>Mbps</th><th>% dùng</th><th>Lỗi / rớt</th></tr></thead>
                  <tbody>
                    {cur.links.map((l) => (
                      <tr key={l.source + l.target + (l.iface ?? '')}>
                        <td><span className={'dot ' + (l.up ? 'dot-up' : 'dot-down')} /> {l.source} ↔ {l.target} <span className="muted mono small">{l.iface}</span></td>
                        <td className="num">{fmtNum(l.mbps)}{l.capacity ? ` / ${fmtNum(l.capacity)}` : ''}</td>
                        <td className="num">{l.util == null ? '—' : `${fmtNum(l.util)} %`}</td>
                        <td className="num">{l.errors == null ? '—' : l.errors}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <EmptyState title="Không có liên kết" />
            )}
          </div>
        </div>
      )}
    </div>
  )
}
