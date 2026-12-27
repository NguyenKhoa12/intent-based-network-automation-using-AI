import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { useCan } from '../../../auth/useCan'
import { useAuth } from '../../../auth/useAuth'
import { pendingNote, refreshIntents } from '../../../api/intents'
import { downloadFile, getDefaultConfig, importConfig, restoreDefaultConfig } from '../../../api/nms'
import IntentResult from '../../../components/intent/IntentResult'
import RevisionDiff from '../../../components/intent/RevisionDiff'
import { fmtTime } from '../../../utils/format'
import { Card, SettingsPage } from '../../../components/ui/Settings'

// Một dòng của trang sao lưu hệ thống
function SysRow({ icon, label, desc, end }) {
  return (
    <div className="g-row no-value stack">
      <span className="g-row-icon"><Icon name={icon} size={18} /></span>
      <span className="g-row-main"><span className="g-row-label">{label}</span><span className="g-row-desc">{desc}</span></span>
      <span className="g-row-end">{end}</span>
    </div>
  )
}

// Dây đang ngắt, đường WAN bị làm xấu sẽ được trả về; thiết bị thêm sau chỉ liệt kê để người dùng tự gỡ
function NetChanges({ net }) {
  if (!net.running) return <div className="msg msg-warning">Mạng chưa chạy: chỉ khôi phục được intent, chưa kiểm tra được dây, WAN và thiết bị.</div>
  return (
    <>
      {net.links.map((l) => <div key={`${l.a}-${l.b}`} className="msg msg-success">Nối lại dây <b>{l.a} ↔ {l.b}</b></div>)}
      {net.wans.map((w) => <div key={`${w.site}-${w.wan}`} className="msg msg-success">Trả đường <b>{w.label}</b> của <b>{w.site}</b> về như cũ (đang bị đặt {w.text})</div>)}
      <ExtraDevices names={net.extra} />
    </>
  )
}

// Thiết bị, máy thêm sau bản mặc định
function ExtraDevices({ names }) {
  if (!names?.length) return null
  return (
    <div className="msg msg-warning">
      Thêm sau bản mặc định, bạn tự gỡ: <b>{names.join(', ')}</b>. Switch rút ở <Link to="/network/onboarding">Hạ tầng › Tiếp nhận thiết bị</Link>,
      chi nhánh đóng ở <Link to="/network/sites">Hạ tầng › Chi nhánh</Link>.
    </div>
  )
}

// Khôi phục mạng về bản mặc định: xem trước khác biệt rồi xác nhận, chỉ Super Admin
function DefaultRestore() {
  const { user } = useAuth()
  const [view, setView] = useState(null)
  const [seen, setSeen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  if (user?.role !== 'super_admin') return null
  const open = async () => {
    setBusy(true)
    try {
      setSeen(false)
      setView(await getDefaultConfig())
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }
  const run = async () => {
    setBusy(true)
    try {
      const r = await restoreDefaultConfig(view.current)
      setResult({ title: r.summary, ...r })
      toast(pendingNote(r) ?? 'Đã khôi phục cấu hình mặc định')
    } catch (e) {
      toast(e.message, 'error')
    }
    setView(null)
    setBusy(false)
    refreshIntents()
  }
  return (
    <>
      <IntentResult result={result} onClose={() => setResult(null)} />
      {result?.repaired?.length > 0 && <div className="msg msg-success">{result.repaired.join('; ')}.</div>}
      {result?.repair_errors?.map((e) => <div key={e} className="msg msg-error">{e}</div>)}
      <ExtraDevices names={result?.extra} />
      <Card title="Khôi phục mặc định" desc="Trả mạng về trạng thái chuẩn đã lưu sau khi thử: intent, dây đang ngắt, đường WAN bị làm xấu. Chỉ Super Admin.">
        <SysRow icon="refresh" label="Khôi phục mặc định" desc="Xem trước những gì sẽ đổi, xác nhận rồi áp dụng ngay. Lịch sử phiên bản vẫn giữ, có thể quay lại."
          end={<button type="button" className="btn btn-ghost" disabled={busy} onClick={open}>Xem trước...</button>} />
      </Card>
      {view && (
        <Modal title="Khôi phục mặc định" onClose={() => !busy && setView(null)} wide>
          <div className="modal-body">
            <dl className="kv">
              <dt>Mạng</dt><dd>{view.label}</dd>
              <dt>Đang dùng</dt><dd>{view.current ? `phiên bản #${view.current}` : 'chưa có cấu hình'}</dd>
              <dt>Bản mặc định</dt><dd>{view.total} intent, lưu từ phiên bản #{view.revision} lúc {fmtTime(view.saved_at * 1000)}</dd>
            </dl>
            <h4 style={{ margin: '14px 0 8px' }}>Thay đổi khi khôi phục</h4>
            <RevisionDiff diff={view.diff} empty={view.same ? 'Mạng đang giống bản mặc định, không có gì để khôi phục.' : 'Intent đang giống bản mặc định.'} />
            <NetChanges net={view.net} />
            {!view.same && (
              <>
                <p className="field-hint">Không tự gỡ thiết bị hay chi nhánh đã thêm, không đổi tài khoản, cài đặt AI hay dữ liệu đo.</p>
                <label className="check">
                  <input type="checkbox" checked={seen} disabled={busy} onChange={(e) => setSeen(e.target.checked)} /> Tôi đã xem các thay đổi trên và muốn áp dụng lên mạng
                </label>
              </>
            )}
          </div>
          <div className="modal-foot">
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => setView(null)}>{view.same ? 'Đóng' : 'Hủy'}</button>
            {!view.same && (
              <button type="button" className="btn btn-danger" disabled={!seen || busy} onClick={run}>{busy ? 'Đang khôi phục...' : 'Khôi phục mặc định'}</button>
            )}
          </div>
        </Modal>
      )}
    </>
  )
}

// Sao lưu cơ sở dữ liệu, xuất / nhập cấu hình intent
function DataSystem() {
  const canSystem = useCan('settings.system')
  const canUsers = useCan('users.manage')
  const canWrite = useCan('config.write')
  const [importing, setImporting] = useState(null)
  const [result, setResult] = useState(null)
  const fileRef = useRef(null)
  const dl = (url, name) => downloadFile(url, name).catch((e) => toast(e.message, 'error'))
  const pick = (e) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    f.text().then((t) => {
      try {
        const doc = JSON.parse(t)
        if (doc.format !== 'netadmin-ibn-export') throw new Error('x')
        setImporting(doc)
      } catch {
        toast('File không phải bản xuất cấu hình của hệ thống này.', 'error')
      }
    })
  }
  const runImport = async (apply) => {
    try {
      const r = await importConfig(importing, Object.keys(importing.networks), apply)
      setResult(r.results)
      toast(`Đã nhập ${r.results.filter((x) => x.ok).length}/${r.results.length} mạng`)
    } catch (e) {
      toast(e.message, 'error')
    }
    setImporting(null)
  }
  return (
    <>
      <Card title="Sao lưu hệ thống" desc="Dữ liệu của hệ thống quản trị nằm trong một file SQLite trên máy chạy backend (intent theo phiên bản, nhật ký, cảnh báo, người dùng, sao lưu cấu hình thiết bị...).">
        <SysRow icon="database" label="Tải bản sao cơ sở dữ liệu" desc="Bản sao nhất quán (SQLite online backup) — chứa băm mật khẩu và khóa bí mật đã lưu, chỉ Super Admin tải được. Khôi phục: dừng backend, chép đè file DB_PATH."
          end={<button type="button" className="btn btn-ghost" disabled={!canUsers} onClick={() => dl('/api/system/backup', 'netadmin.db')}><Icon name="download" size={16} /> Tải .db</button>} />
        <SysRow icon="intents" label="Xuất cấu hình intent" desc="Cấu hình intent hiện tại của mọi mạng + ngưỡng cảnh báo, dạng JSON (không có mật khẩu / khóa)."
          end={<button type="button" className="btn btn-ghost" disabled={!canWrite && !canSystem} onClick={() => dl('/api/system/export', 'cau-hinh-intent.json')}><Icon name="download" size={16} /> Xuất .json</button>} />
        <SysRow icon="refresh" label="Nhập cấu hình intent" desc="Mỗi mạng trong file thành một lần khôi phục cấu hình: kiểm tra như mọi thay đổi, qua bước phê duyệt nếu đang bật, lịch sử phiên bản giữ nguyên."
          end={<>
            <input ref={fileRef} type="file" accept="application/json,.json" style={{ display: 'none' }} onChange={pick} />
            <button type="button" className="btn btn-ghost" disabled={!canWrite} onClick={() => fileRef.current?.click()}>Chọn file...</button>
          </>} />
        {result && (
          <div style={{ padding: '0 22px 16px' }}>
            {result.map((r) => (
              <div key={r.network} className={'msg ' + (r.ok ? 'msg-success' : 'msg-error')}>
                <b>{r.label ?? r.network}</b>: {r.ok ? `${r.summary}${r.pending ? ` — chờ duyệt (yêu cầu #${r.request})` : r.revision ? ` → phiên bản #${r.revision}` : ''}` : r.error}
              </div>
            ))}
          </div>
        )}
        <SysRow icon="intents" label="Phiên bản cấu hình intent" desc="Lưu trên backend theo từng mạng; quay lại phiên bản cũ"
          end={<Link className="btn btn-ghost" to="/changes/versions">Mở</Link>} />
      </Card>
      {importing && (
        <Modal title="Nhập cấu hình intent" onClose={() => setImporting(null)}>
          <div className="modal-body">
            <p>File xuất lúc {fmtTime(importing.exported_at * 1000)} bởi {importing.exported_by}:</p>
            <ul className="small">
              {Object.entries(importing.networks).map(([k, n]) => <li key={k}><b>{n.label ?? k}</b>: {n.intents.length} intent (phiên bản #{n.revision})</li>)}
            </ul>
            <p className="field-hint">Mạng nào đang có cấu hình khác sẽ được đưa về đúng như file (tạo phiên bản mới). Bước phê duyệt đang bật thì thành yêu cầu chờ duyệt.</p>
          </div>
          <div className="modal-foot">
            <button type="button" className="btn btn-ghost" onClick={() => setImporting(null)}>Hủy</button>
            <button type="button" className="btn btn-ghost" onClick={() => runImport(false)}>Chỉ lưu</button>
            <button type="button" className="btn" onClick={() => runImport(true)}>Lưu và áp dụng</button>
          </div>
        </Modal>
      )}
    </>
  )
}

// Trang Sao lưu và khôi phục
export default function BackupRestorePage() {
  return (
    <SettingsPage lead="Sao lưu cơ sở dữ liệu, xuất / nhập cấu hình intent, khôi phục bản mặc định">
      <DataSystem />
      <DefaultRestore />
    </SettingsPage>
  )
}
