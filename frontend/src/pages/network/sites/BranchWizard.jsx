import { useState } from 'react'
import Modal from '../../../components/ui/Modal'
import { toast } from '../../../components/ui/toast'
import { createBranch, previewBranch } from '../../../api/nms'
import { MODEL_HINTS, lanText } from './branchText'

const STEPS = ['Thông tin', 'Mạng LAN', 'Đường WAN', 'Xem trước']
const NUM = { bw: ['Băng thông (Mbps)', 1], delay: ['Độ trễ (ms)', 1], jitter: ['Jitter (ms)', 0.5], loss: ['Mất gói (%)', 0.1] }

// Thanh bước của trình hướng dẫn
function Steps({ at }) {
  return (
    <ol className="wiz-steps">
      {STEPS.map((s, i) => (
        <li key={s} className={i === at ? 'is-current' : i < at ? 'is-done' : ''}>
          <span className="wiz-num">{i + 1}</span> {s}
        </li>
      ))}
    </ol>
  )
}

// Bước 1: tên, quốc gia, loại, địa chỉ của chi nhánh
function InfoStep({ f, set, opts, code }) {
  return (
    <>
      <p className="field-hint">Chi nhánh mới sẽ có mã <b>{code}</b>, router <span className="mono">r{code.slice(2)}</span> và dải LAN <span className="mono">10.{code.slice(2)}.0.0/24</span>.</p>
      <div className="field mt">
        <label htmlFor="bw-name">Tên chi nhánh</label>
        <input id="bw-name" className="input" value={f.name} maxLength={80} placeholder="vd. Chi nhánh Cần Thơ" autoFocus required
          onChange={(e) => set({ name: e.target.value })} />
      </div>
      <div className="inline-fields">
        <div className="field" style={{ flex: 1 }}>
          <label htmlFor="bw-country">Quốc gia</label>
          <input id="bw-country" className="input" list="bw-countries" value={f.country} maxLength={60} placeholder="vd. Việt Nam, Trung Quốc, Hoa Kỳ"
            onChange={(e) => set({ country: e.target.value })} />
          <datalist id="bw-countries">{(opts.countries ?? []).map((c) => <option key={c} value={c} />)}</datalist>
        </div>
        <div className="field" style={{ width: 220 }}>
          <label htmlFor="bw-kind">Loại chi nhánh</label>
          <select id="bw-kind" className="input" value={f.kind} onChange={(e) => set({ kind: e.target.value })}>
            {opts.kinds.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
          </select>
        </div>
      </div>
      <div className="field">
        <label htmlFor="bw-addr">Địa chỉ</label>
        <input id="bw-addr" className="input" value={f.address} maxLength={200} placeholder="Số nhà, đường, quận / huyện, thành phố"
          onChange={(e) => set({ address: e.target.value })} />
      </div>
    </>
  )
}

// Bước 2: mô hình LAN, số switch truy cập, số máy, DHCP
function LanStep({ f, set, opts, code }) {
  const m = opts.models.find((x) => x.id === f.lan_model)
  const pick = (id) => {
    const n = opts.models.find((x) => x.id === id)
    set({ lan_model: id, access: Math.min(Math.max(f.access, n.access[0]), n.access[1]), per_access: Math.min(Math.max(f.per_access, n.per[0]), n.per[1]) })
  }
  return (
    <>
      <div className="wiz-models" role="radiogroup" aria-label="Mô hình LAN">
        {opts.models.map((x) => (
          <label key={x.id} className={'wiz-model' + (x.id === f.lan_model ? ' is-on' : '')}>
            <input type="radio" name="lan_model" value={x.id} checked={x.id === f.lan_model} onChange={() => pick(x.id)} />
            <b>{x.label}</b>
            <span className="muted small">{MODEL_HINTS[x.id]}</span>
          </label>
        ))}
      </div>
      <div className="inline-fields mt">
        {m.access[1] > m.access[0] && (
          <div className="field" style={{ width: 200 }}>
            <label htmlFor="bw-acc">Số switch truy cập ({m.access[0]}–{m.access[1]})</label>
            <input id="bw-acc" className="input" type="number" min={m.access[0]} max={m.access[1]} value={f.access} required
              onChange={(e) => set({ access: Number(e.target.value) })} />
          </div>
        )}
        <div className="field" style={{ width: 200 }}>
          <label htmlFor="bw-per">{f.lan_model === 'flat' ? 'Số máy' : 'Số máy mỗi switch truy cập'} ({m.per[0]}–{m.per[1]})</label>
          <input id="bw-per" className="input" type="number" min={m.per[0]} max={m.per[1]} value={f.per_access} required
            onChange={(e) => set({ per_access: Number(e.target.value) })} />
        </div>
      </div>
      <div className="check-row">
        <label className="check">
          <input type="checkbox" checked={f.dhcp} onChange={(e) => set({ dhcp: e.target.checked })} /> DHCP tại chỗ trên router chi nhánh (cấp .200–.249, giữ IP cố định theo MAC)
        </label>
      </div>
      <p className="field-hint">{lanText({ ...f, access: m.access[1] > m.access[0] ? f.access : m.access[0] }, opts.models)}: máy đặt tên nối tiếp h lớn nhất đang có, IP từ 10.{code.slice(2)}.0.11.</p>
    </>
  )
}

// Bước 3: chọn đường WAN và thông số từng đường
function WanStep({ f, set, opts }) {
  const toggle = (w, on) => {
    const next = { ...f.wans }
    if (on) next[w] = { ...opts.wans.find((x) => x.id === w).default }
    else delete next[w]
    set({ wans: next })
  }
  const change = (w, k, v) => set({ wans: { ...f.wans, [w]: { ...f.wans[w], [k]: v === '' ? '' : Number(v) } } })
  return (
    <>
      <p className="field-hint">Mỗi đường là một cổng của router chi nhánh nối vào mạng nhà cung cấp, cùng dải với trụ sở. Đường Internet / LTE cho phép ra Internet trực tiếp (DIA).</p>
      {opts.wans.map((w) => {
        const p = f.wans[w.id]
        return (
          <fieldset key={w.id} className="wiz-wan">
            <label className="check-label">
              <input type="checkbox" checked={!!p} onChange={(e) => toggle(w.id, e.target.checked)} /> {w.label}
              {w.dia && <span className="badge">DIA</span>}
            </label>
            {p && (
              <div className="inline-fields">
                {Object.entries(NUM).map(([k, [label, step]]) => (
                  <div className="field" key={k}>
                    <label htmlFor={`bw-${w.id}-${k}`}>{label}</label>
                    <input id={`bw-${w.id}-${k}`} className="input" type="number" step={step} min={opts.limits[k][0]} max={opts.limits[k][1]}
                      value={p[k]} required onChange={(e) => change(w.id, k, e.target.value)} />
                  </div>
                ))}
              </div>
            )}
          </fieldset>
        )
      })}
    </>
  )
}

// Bước 4: kế hoạch hệ thống lập trên mạng đang chạy (thiết bị, địa chỉ, tuyến thêm trên router khác)
function PreviewStep({ pv, opts }) {
  const lay = pv.layout
  const routes = Object.entries(pv.routes)
  const labels = Object.fromEntries(opts.wans.map((w) => [w.id, w.label]))
  return (
    <>
      <dl className="kv small">
        <dt>Mã chi nhánh</dt><dd><b>{pv.code}</b> · {pv.profile.name} · {pv.profile.role}</dd>
        {(pv.profile.address || pv.profile.country) && <><dt>Vị trí</dt><dd>{[pv.profile.address, pv.profile.country].filter(Boolean).join(', ')}</dd></>}
        <dt>Router biên</dt><dd><span className="mono">{lay.router.name}</span> · LAN <span className="mono">{lay.lan}</span>, gateway <span className="mono">{lay.gw}</span></dd>
        <dt>Mạng LAN</dt><dd>{lanText(pv.spec, opts.models)}</dd>
        <dt>Switch</dt><dd>{lay.switches.map((s) => <div key={s.name}><span className="mono">{s.name}</span> · {s.label}</div>)}</dd>
        <dt>Máy</dt><dd>{lay.hosts.map((h) => <span key={h.name} className="nowrap"><span className="mono">{h.name}</span> {h.ip.split('/')[0]}&nbsp;&nbsp; </span>)}</dd>
        <dt>Đường WAN</dt>
        <dd>{Object.entries(lay.wans).map(([w, v]) => (
          <div key={w}>{labels[w]}: <span className="mono">{v.ip}</span> · {v.bw} Mbps, {v.delay} ms{v.jitter ? `, jitter ${v.jitter} ms` : ''}{v.loss ? `, mất ${v.loss}%` : ''}</div>
        ))}</dd>
        <dt>Internet trực tiếp</dt><dd>{pv.dia.length ? `NAT ra Internet qua ${pv.dia.map((w) => labels[w]).join(', ')}` : 'Không'}</dd>
        <dt>DHCP</dt><dd>{pv.spec.dhcp ? `dnsmasq trên ${lay.router.name}, dải .200–.249` : 'Không'}</dd>
        <dt>Router khác</dt>
        <dd>{routes.length ? routes.map(([r, n]) => <div key={r}><span className="mono">{r}</span>: thêm {n} tuyến tới {lay.lan}</div>) : 'Không router nào chung đường WAN với chi nhánh này'}</dd>
      </dl>
      {pv.notes.length > 0 && <div className="msg msg-warning mt">{pv.notes.map((n) => <div key={n}>{n}</div>)}</div>}
      <p className="field-hint mt">
        Gửi duyệt chỉ lưu yêu cầu. Khi người có quyền duyệt, hệ thống dựng chi nhánh vào mạng đang chạy (các chi nhánh khác không bị gián đoạn),
        cấu hình định tuyến SD-WAN, DIA, uRPF, CoPP, DSCP, DHCP, DNS, NetFlow rồi áp dụng lại intent.
      </p>
    </>
  )
}

// Trình hướng dẫn 4 bước mở chi nhánh mới: nhập thông tin, xem trước kế hoạch, gửi duyệt
export default function BranchWizard({ network, opts, code, onSaved, onClose }) {
  const [at, setAt] = useState(0)
  const [f, setF] = useState({
    name: '', country: opts.country ?? '', kind: 'branch', address: '', lan_model: 'two_tier', access: 2, per_access: 3, dhcp: true,
    wans: Object.fromEntries(opts.wans.filter((w) => w.id !== 'lte').map((w) => [w.id, { ...w.default }])),
  })
  const [pv, setPv] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (patch) => {
    setF((x) => ({ ...x, ...patch }))
    setPv(null)
  }
  const body = () => {
    const m = opts.models.find((x) => x.id === f.lan_model)
    return { ...f, network, access: m.access[1] > m.access[0] ? f.access : m.access[0] }
  }
  const call = async (fn) => {
    setBusy(true)
    setError('')
    try {
      return await fn()
    } catch (err) {
      setError(err.message)
      return null
    } finally {
      setBusy(false)
    }
  }
  const next = async (e) => {
    e.preventDefault()
    if (at === 2) {
      if (!Object.keys(f.wans).length) return setError('Chọn ít nhất một đường WAN')
      const res = await call(() => previewBranch(body()))
      if (!res) return
      setPv(res)
    }
    if (at === 3) {
      const res = await call(() => createBranch(body()))
      if (!res) return
      toast(`Đã gửi yêu cầu mở ${res.code} · ${res.profile.name}, chờ duyệt`)
      onSaved()
      onClose()
      return
    }
    setError('')
    setAt(at + 1)
  }
  return (
    <Modal title="Mở chi nhánh mới" onClose={onClose} wide>
      <form onSubmit={next}>
        <div className="modal-body">
          <Steps at={at} />
          {at === 0 && <InfoStep f={f} set={set} opts={opts} code={code} />}
          {at === 1 && <LanStep f={f} set={set} opts={opts} code={code} />}
          {at === 2 && <WanStep f={f} set={set} opts={opts} />}
          {at === 3 && pv && <PreviewStep pv={pv} opts={opts} />}
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <span style={{ flex: 1 }} />
          {at > 0 && <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => { setError(''); setAt(at - 1) }}>Quay lại</button>}
          <button type="submit" className="btn" disabled={busy}>
            {busy ? 'Đang kiểm tra...' : at === 2 ? 'Xem trước kế hoạch' : at === 3 ? 'Gửi duyệt' : 'Tiếp'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
