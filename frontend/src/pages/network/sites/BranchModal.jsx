import { useState } from 'react'
import Modal from '../../../components/ui/Modal'
import { toast } from '../../../components/ui/toast'
import { approveBranch, cancelBranch, closeBranch, rejectBranch } from '../../../api/nms'
import { BRANCH_STATUS } from '../../../data/useBranches'
import { fmtTime } from '../../../utils/format'
import { lanText, wanText } from './branchText'

// Giây -> chuỗi thời gian, không có thì —
const ts = (sec) => (sec ? fmtTime(sec * 1000) : '—')

// Thông tin một yêu cầu chi nhánh: hồ sơ, quy mô, đường WAN, ai gửi / duyệt / đóng
function Facts({ r, opts }) {
  const p = r.profile ?? {}
  const labels = Object.fromEntries(opts.wans.map((w) => [w.id, w.label]))
  return (
    <dl className="kv small">
      <dt>Mã chi nhánh</dt><dd><b>{r.code}</b></dd>
      <dt>Tên</dt><dd>{p.name}{p.role ? ` · ${p.role}` : ''}</dd>
      {(p.city || p.country || p.region) && <><dt>Vị trí</dt><dd>{[p.city, p.country ?? p.region].filter(Boolean).join(' · ')}</dd></>}
      {p.address && <><dt>Địa chỉ</dt><dd>{p.address}</dd></>}
      <dt>Mạng LAN</dt><dd>{lanText(r.spec, opts.models)}{r.spec?.dhcp ? ' · DHCP tại chỗ' : ''}</dd>
      <dt>Đường WAN</dt><dd>{wanText(r.spec?.wans, labels)}</dd>
      <dt>Gửi bởi</dt><dd>{r.created_by ?? '—'} · {ts(r.created_at)}</dd>
      {r.decided_by && <><dt>{r.status === 'rejected' ? 'Từ chối bởi' : 'Duyệt bởi'}</dt><dd>{r.decided_by} · {ts(r.decided_at)}</dd></>}
      {r.built_at && <><dt>Dựng xong</dt><dd>{ts(r.built_at)}</dd></>}
      {r.removed_by && <><dt>Đóng bởi</dt><dd>{r.removed_by} · {ts(r.removed_at)}</dd></>}
      {r.note && <><dt>{r.status === 'failed' ? 'Lỗi' : 'Ghi chú'}</dt><dd className={r.status === 'failed' ? 'text-warn' : ''}>{r.note}</dd></>}
      {r.layout && <Layout lay={r.layout} labels={labels} />}
    </dl>
  )
}

// Thiết bị và địa chỉ của chi nhánh đã dựng (các dòng của danh sách thông tin)
function Layout({ lay, labels }) {
  return (
    <>
      <dt>Router biên</dt><dd><span className="mono">{lay.router.name}</span> · LAN <span className="mono">{lay.lan}</span>, gateway <span className="mono">{lay.gw}</span></dd>
      <dt>Switch</dt><dd>{lay.switches.map((s) => <div key={s.name}><span className="mono">{s.name}</span> · {s.label}</div>)}</dd>
      <dt>Máy</dt>
      <dd>{lay.hosts.map((h) => <div key={h.name}><span className="mono">{h.name}</span> · {h.label} · <span className="mono">{h.ip}</span>{h.mac && <span className="muted mono"> · {h.mac}</span>}</div>)}</dd>
      <dt>Địa chỉ WAN</dt><dd>{Object.entries(lay.wans).map(([w, v]) => <div key={w}>{labels[w]}: <span className="mono">{v.ip}</span></div>)}</dd>
    </>
  )
}

// Các bước hệ thống đã làm khi dựng / đóng chi nhánh
function Result({ res }) {
  const a = res.apply
  return (
    <div className="mt">
      <ul className="small">{res.steps.map((s) => <li key={s}>{s}</li>)}</ul>
      {a && <p className="small mt">{a.applied ? `Áp dụng lại ${a.ok ?? 0}/${a.total ?? 0} intent.` : `Chưa áp dụng lại intent: ${a.reason ?? ''}`}</p>}
      {res.warnings.length > 0 && <div className="msg msg-warning mt">{res.warnings.map((w) => <div key={w}>{w}</div>)}</div>}
    </div>
  )
}

// Hộp xem chi tiết, duyệt / từ chối / đóng một chi nhánh mở thêm
export default function BranchModal({ network, item: r, opts, running, canWrite, canApprove, onOpenSite, onChanged, onClose }) {
  const [mode, setMode] = useState('')
  const [note, setNote] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState(null)
  const [badge, label] = BRANCH_STATUS[r.status] ?? ['', r.status]
  const run = async (fn, done, keep = false) => {
    setBusy(true)
    setError('')
    try {
      const out = await fn()
      toast(done(out))
      onChanged()
      if (keep) setRes(out)
      else onClose()
    } catch (err) {
      setError(err.message)
    }
    setBusy(false)
  }
  const approve = () => run(() => approveBranch(network, r.id), () => `Đã mở chi nhánh ${r.code} · ${r.profile?.name}`, true)
  const reject = () => run(() => rejectBranch(network, r.id, note || null), () => `Đã từ chối yêu cầu ${r.code}`)
  const cancel = () => run(() => cancelBranch(network, r.id), () => `Đã xóa yêu cầu ${r.code} khỏi danh sách`)
  const close = () => run(() => closeBranch(network, r.id, { confirm, note: note || null }), () => `Đã đóng chi nhánh ${r.code}`, true)
  const decide = canApprove && running
  const shown = res ? res.item : r
  return (
    <Modal title={`${r.code} · ${r.profile?.name ?? ''}`} onClose={onClose} wide>
      <div className="modal-body">
        <p><span className={'badge ' + (BRANCH_STATUS[shown.status]?.[0] ?? badge)}>{BRANCH_STATUS[shown.status]?.[1] ?? label}</span></p>
        {res ? (
          <Result res={res} />
        ) : (
          <>
            {r.status === 'pending' && (
              <p className="mt">
                Duyệt thì hệ thống dựng router, switch, máy và đường WAN của chi nhánh vào mạng đang chạy, thêm tuyến tới chi nhánh trên router
                các site khác (không đổi tuyến cũ), bật DHCP, DNS, NetFlow rồi áp dụng lại intent. Các chi nhánh khác không bị gián đoạn.
              </p>
            )}
            <div className="mt"><Facts r={r} opts={opts} /></div>
            {mode === 'reject' && (
              <div className="field mt">
                <label htmlFor="br-note">Lý do từ chối</label>
                <input id="br-note" className="input" value={note} maxLength={300} placeholder="vd. Chưa có ngân sách" onChange={(e) => setNote(e.target.value)} autoFocus />
              </div>
            )}
            {mode === 'close' && (
              <div className="mt">
                <div className="msg msg-warning">
                  Đóng chi nhánh gỡ router {r.layout?.router?.name}, {r.layout?.switches?.length ?? 0} switch, {r.layout?.hosts?.length ?? 0} máy khỏi mạng và gỡ
                  tuyến tới {r.layout?.lan} trên router các site khác. Intent nhắc tới chi nhánh hoặc thiết bị của nó phải xóa trước.
                </div>
                <div className="inline-fields mt">
                  <div className="field" style={{ width: 200 }}>
                    <label htmlFor="br-confirm">Gõ mã {r.code} để xác nhận</label>
                    <input id="br-confirm" className="input mono" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoFocus />
                  </div>
                  <div className="field" style={{ flex: 1 }}>
                    <label htmlFor="br-cnote">Lý do</label>
                    <input id="br-cnote" className="input" value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
                  </div>
                </div>
              </div>
            )}
            {!running && ['pending', 'failed', 'active'].includes(r.status) && (
              <p className="field-hint mt">Mạng chưa chạy: chỉ duyệt hay đóng chi nhánh được khi mạng đang chạy.</p>
            )}
            {!canApprove && ['pending', 'failed', 'active'].includes(r.status) && (
              <p className="field-hint mt">Cần quyền duyệt thay đổi (Network Admin hoặc Super Admin) để duyệt, từ chối hay đóng chi nhánh.</p>
            )}
          </>
        )}
        {error && <p className="field-error">{error}</p>}
      </div>
      <div className="modal-foot">
        {shown.status === 'active' && (
          <button type="button" className="btn btn-ghost" onClick={() => onOpenSite(r.code)}>Xem chi nhánh</button>
        )}
        {!res && !mode && canWrite && ['pending', 'failed', 'rejected', 'removed'].includes(r.status) && (
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={cancel}>
            {r.status === 'pending' ? 'Hủy yêu cầu' : 'Xóa khỏi danh sách'}
          </button>
        )}
        <span style={{ flex: 1 }} />
        <button type="button" className="btn btn-ghost" onClick={mode && !res ? () => { setMode(''); setError('') } : onClose}>{mode && !res ? 'Quay lại' : 'Đóng'}</button>
        {!res && !mode && decide && r.status === 'pending' && (
          <button type="button" className="btn btn-danger" disabled={busy} onClick={() => setMode('reject')}>Từ chối</button>
        )}
        {!res && mode === 'reject' && <button type="button" className="btn btn-danger" disabled={busy} onClick={reject}>Từ chối yêu cầu</button>}
        {!res && !mode && decide && r.status === 'active' && (
          <button type="button" className="btn btn-danger" onClick={() => setMode('close')}>Đóng chi nhánh</button>
        )}
        {!res && mode === 'close' && (
          <button type="button" className="btn btn-danger" disabled={busy || confirm.trim().toUpperCase() !== r.code} onClick={close}>
            {busy ? 'Đang gỡ...' : 'Đóng chi nhánh'}
          </button>
        )}
        {!res && !mode && decide && ['pending', 'failed'].includes(r.status) && (
          <button type="button" className="btn" disabled={busy} onClick={approve}>
            {busy ? 'Đang dựng chi nhánh...' : r.status === 'failed' ? 'Thử dựng lại' : 'Duyệt và dựng'}
          </button>
        )}
      </div>
    </Modal>
  )
}
