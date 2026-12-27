import { useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import IntentResult from '../../../components/intent/IntentResult'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { applyIntents, checkAssurance, exportIntentFile, refreshIntents, setAutoFix, verifyIntents } from '../../../api/intents'
import { useAuth } from '../../../auth/useAuth'
import { useCan } from '../../../auth/useCan'
import { netLink } from '../../../config/site'
import { useIntentView } from '../../../data/useIntentView'
import { useScope } from '../../../data/scope'
import { downloadText, networkTitle } from '../../../utils/format'
import AssurancePanel from './AssurancePanel'
import IntentFileModal from './IntentFileModal'
import IntentList from './IntentList'

// Trang Danh sách intent
export default function IntentsPage() {
  const { data, key, netParam, last, setLast } = useIntentView()
  const scope = useScope()
  const isRunning = !!data?.is_running
  const canWrite = useCan('config.write')
  const { user } = useAuth()
  const canControl = useCan('network.control')
  const waiting = data?.approval?.pending ?? 0
  const [busy, setBusy] = useState('')
  const { search } = useLocation()
  const [importing, setImporting] = useState(false)

  const net = data?.network ?? {}
  const run = async (k, fn) => {
    setBusy(k)
    try {
      return await fn()
    } catch (e) {
      toast(e.message, 'error')
      return null
    } finally {
      setBusy('')
      refreshIntents()
    }
  }
  const applyAll = async () => {
    const r = await run('apply', applyIntents)
    if (r) setLast({ title: 'Áp dụng lại toàn bộ intent', apply: r })
  }
  const verifyAll = async () => {
    const r = await run('verify', () => verifyIntents(null))
    if (r) setLast({ title: 'Kiểm chứng tất cả intent đang áp dụng', verify: r })
  }
  const checkNow = async () => {
    const r = await run('check', checkAssurance)
    if (r) setLast({ title: 'Đối chiếu cấu hình thật trên switch', check: r })
  }
  const exportFile = async () => {
    const r = await run('export', () => exportIntentFile(key, 'yaml'))
    if (r) {
      downloadText(r.filename, r.content, r.format === 'yaml' ? 'application/yaml' : 'application/json')
      toast(`Đã xuất ${r.count} intent (phiên bản #${r.revision ?? 0}) ra ${r.filename}`)
    }
  }
  const toggleAutoFix = async () => {
    const on = !data?.assurance?.auto_fix
    const r = await run('autofix', () => setAutoFix(on))
    if (r) toast(on ? 'Đã bật tự khắc phục' : 'Đã tắt tự khắc phục: vòng Assurance chỉ phát hiện và cảnh báo')
  }

  if (new URLSearchParams(search).has('intent')) return <Navigate to={`/policy/create${search}`} replace />

  const result = <IntentResult result={last} onClose={() => setLast(null)} />

  let netMsg
  if (!data) netMsg = <span className="muted">Đang tải...</span>
  else if (!key) netMsg = <span className="muted">{data.error ? `Không tải được cấu hình: ${data.error} Đang thử lại...` : 'Đang tải...'}</span>
  else if (!net.available) netMsg = <span>Dịch vụ điều khiển chưa chạy: intent được lưu nhưng chưa áp dụng được. <span className="muted small">({net.reason})</span></span>
  else if (!isRunning) {
    netMsg = (
      <span>
        <b>{networkTitle(data.network_label)}</b> chưa chạy: cấu hình được lưu và sẽ <b>tự áp dụng</b> khi netlab-agent dựng xong mạng (xem{' '}
        <Link to={netLink('/system/lab', netParam)}>Hệ thống › Mạng mô phỏng</Link>).
        {net.running && <span className="muted"> (Mạng đang chạy: {net.label} — cấu hình của mạng đó không bị ảnh hưởng.)</span>}
      </span>
    )
  } else {
    netMsg = (
      <span>
        <b>{networkTitle(data.network_label)}</b> đang chạy ({{ bridge: 'switch tự học', onos: 'OVS + ONOS' }[net.switch] || 'OVS + controller'}): thay đổi được áp dụng ngay.
        {!['bridge', 'onos'].includes(net.switch) && <span className="small" style={{ color: 'var(--warning)' }}> Intent VLAN chỉ áp dụng được ở chế độ switch tự học hoặc OVS + ONOS.</span>}
      </span>
    )
  }
  const canCompose = canWrite && !scope.readOnly && !!key

  const header = (
    <>
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <div>
            <h2>
              Intent Engine — {scope.data?.org?.name ?? data?.network_label ?? '...'}{' '}
              {scope.codes && <span className="badge badge-primary" title="Phạm vi đang xem (ô chọn trên thanh trên cùng)">Đang xem: {scope.label}</span>}
            </h2>
          </div>
          <div className="page-actions">
            {canWrite && !scope.managed && (
              <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy || !isRunning} onClick={applyAll} title="Đưa mạng về đúng phiên bản hiện tại: so với cấu hình đang có trên switch, chỉ sửa phần lệch">
                <Icon name="refresh" size={14} /> {busy === 'apply' ? 'Đang áp dụng...' : 'Áp dụng lại toàn bộ'}
              </button>
            )}
            {canControl && (
              <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy || !isRunning} onClick={verifyAll}>
                <Icon name="check" size={14} /> {busy === 'verify' ? 'Đang ping...' : 'Kiểm chứng tất cả'}
              </button>
            )}
            {key && (
              <button type="button" className="btn btn-ghost btn-sm" disabled={!!busy} onClick={exportFile} title="Tải bộ intent hiện tại về máy dạng file khai báo YAML (nhập lại được)">
                <Icon name="download" size={14} /> {busy === 'export' ? 'Đang xuất...' : 'Xuất ra file'}
              </button>
            )}
            {canCompose && (
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setImporting(true)} title="Nhập nhiều intent cùng lúc từ file khai báo YAML / JSON">
                <Icon name="upload" size={14} /> Nhập từ file
              </button>
            )}
            {canCompose && (
              <Link className="btn btn-sm" to={netLink('/policy/create', netParam)}><Icon name="plus" size={14} /> Tạo intent</Link>
            )}
          </div>
        </div>
        <div className="card-body small">
          <dl className="kv">
            <dt>Mạng</dt><dd>{netMsg}</dd>
            {data && (
              <>
                <dt>Phiên bản cấu hình hiện tại</dt>
                <dd>
                  <b>{data.revision ? `#${data.revision}` : 'chưa có'}</b>
                  {' · '}<Link to={netLink('/changes/versions', netParam)}>lịch sử phiên bản, quay lại phiên bản cũ</Link>
                </dd>
              </>
            )}
            {data?.approval && (
              <>
                <dt>Bước phê duyệt</dt>
                <dd>
                  <b>{data.approval.required ? 'bật' : 'tắt'}</b>
                  <span className="muted">
                    {data.approval.required && (data.approval.bypass
                      ? ' — bạn là Super Admin nên thay đổi của bạn lưu và triển khai ngay, vẫn ghi vào yêu cầu thay đổi và lịch sử phiên bản'
                      : ' — thay đổi intent được duyệt rồi mới thành phiên bản và triển khai')}
                  </span>
                  {waiting > 0 && <> · <Link to={netLink('/changes/requests', netParam)}>{waiting} yêu cầu đang chờ duyệt</Link></>}
                </dd>
              </>
            )}
          </dl>
          {isRunning && (
            <AssurancePanel
              a={data?.assurance}
              intents={data?.intents}
              network={key}
              revision={data?.revision}
              busy={busy}
              canControl={canControl}
              canToggle={user?.role === 'super_admin'}
              onCheck={checkNow}
              onToggle={toggleAutoFix}
            />
          )}
        </div>
      </div>
      {result}
      {importing && canCompose && <IntentFileModal network={key} bypass={!!(data?.approval?.required && data.approval.bypass)} onClose={() => setImporting(false)} onDone={setLast} />}
    </>
  )

  return <IntentList top={header} data={data} canWrite={canWrite} canControl={canControl} onResult={setLast} />
}
