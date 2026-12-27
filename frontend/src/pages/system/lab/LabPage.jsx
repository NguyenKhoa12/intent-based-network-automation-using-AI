import { useState } from 'react'
import CodeBlock from '../../../components/ui/CodeBlock'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { useStore } from '../../../data/store'
import { deleteTemplate, saveTemplate } from '../../../data/actions'
import { nameWithTech } from '../../../utils/devices'
import RunPanel from './RunPanel'
import PlugPanel from './PlugPanel'
import NetworkGate from '../../../components/network/NetworkGate'
import { useNetworkView } from '../../../data/useNetworkView'

const SETUP = [
  '# [Máy ảo] Lần đầu: chạy ONOS 2.7.0 bằng Docker (KHÔNG bật app fwd)',
  'sudo docker run -d --name onos -p 6653:6653 -p 8181:8181 -p 8101:8101 -e ONOS_APPS=drivers,openflow,gui2 onosproject/onos:2.7.0',
  '# [Máy ảo] Lần đầu: tài khoản ONOS cho netlab-agent (file ngoài repo, chỉ root đọc), rồi khởi động lại dịch vụ',
  'sudo mkdir -p /etc/netlab',
  "printf 'ONOS_USER=<tài khoản ONOS>\\nONOS_PASSWORD=<mật khẩu ONOS>\\n' | sudo tee /etc/netlab/onos.env >/dev/null",
  'sudo chmod 600 /etc/netlab/onos.env',
  '# [Máy ảo] Lần đầu: ONOS tự bật cùng máy ảo (netlab-agent chờ ONOS tối đa 10 phút rồi mới dựng mạng)',
  'sudo systemctl enable docker',
  'sudo docker update --restart unless-stopped onos',
  '# [Máy ảo] Dựng lại mạng để switch SDN nối ONOS',
  'sudo systemctl restart netlab-agent',
  '# Mạng có đánh dấu sdn="onos" chỉ nối các switch đó; switch còn lại tự học.',
]

// Sao chép lệnh vào bộ nhớ tạm
function copyCmd(cmd) {
  navigator.clipboard?.writeText(cmd).then(() => toast('Đã sao chép lệnh, dán vào terminal máy ảo'), () => toast('Đã tạo lệnh'))
}

// Hộp tạo / sửa mẫu lệnh
function TemplateModal({ template, onClose }) {
  const [f, setF] = useState(template ?? { name: '', body: '' })
  return (
    <Modal title={template ? 'Sửa mẫu lệnh' : 'Tạo mẫu lệnh'} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); saveTemplate(f); toast('Đã lưu mẫu'); onClose() }}>
        <div className="modal-body">
          <div className="field"><label htmlFor="tp-name">Tên mẫu</label><input id="tp-name" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} required autoFocus /></div>
          <div className="field">
            <label htmlFor="tp-body">Nội dung</label>
            <textarea id="tp-body" className="input mono" rows={6} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} required />
            <span className="field-hint">Biến viết dạng {'{{ten_bien}}'}, khi dùng mẫu sẽ hỏi giá trị.</span>
          </div>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn">Lưu</button>
        </div>
      </form>
    </Modal>
  )
}

// Điền biến vào mẫu lệnh
function UseTemplate({ template }) {
  const vars = [...new Set([...template.body.matchAll(/\{\{\s*(\w+)\s*\}\}/g)].map((m) => m[1]))]
  const [vals, setVals] = useState({})
  const rendered = template.body.replace(/\{\{\s*(\w+)\s*\}\}/g, (_, k) => vals[k] || `{{${k}}}`)
  return (
    <div className="card-body">
      <div className="form-grid">
        {vars.map((v) => (
          <div className="field" key={v}>
            <label htmlFor={`tv-${template.id}-${v}`}>{v}</label>
            <input id={`tv-${template.id}-${v}`} className="input" value={vals[v] ?? ''} onChange={(e) => setVals({ ...vals, [v]: e.target.value })} />
          </div>
        ))}
      </div>
      <CodeBlock lines={rendered.split('\n')} />
    </div>
  )
}

// Lệnh thủ công để gỡ lỗi trong máy ảo: thêm flow OpenFlow cho switch tự học + mẫu lệnh (lưu trên trình duyệt)
function ManualCommands({ live, names, canWrite }) {
  const templates = useStore((s) => s.templates)
  const [flow, setFlow] = useState({ sw: '', priority: '100', match: 'ip,nw_src=10.0.0.1,nw_dst=10.0.0.2', actions: 'drop' })
  const [editing, setEditing] = useState(null)
  const [openTpl, setOpenTpl] = useState(null)
  const [confirm, setConfirm] = useState(null)

  const onos = live?.switch === 'onos'
  const switches = live ? live.nodes.filter((n) => n.type === 'switch').map((n) => n.id) : []
  const plain = live ? live.nodes.filter((n) => n.type === 'switch' && !(onos && n.sdn === 'onos')).map((n) => n.id) : []
  const sw = flow.sw && plain.includes(flow.sw) ? flow.sw : plain[0] || 's1'
  const flowCmd = `ovs-ofctl add-flow ${sw} "priority=${flow.priority},${flow.match},actions=${flow.actions}"`

  return (
    <div className="card">
      <div className="card-head">
        <div><h2>Lệnh thủ công</h2><p>Sinh lệnh để chạy tay trong máy ảo khi cần gỡ lỗi. Cấu hình hằng ngày nên dùng intent.</p></div>
        {canWrite && <button type="button" className="btn btn-sm" onClick={() => setEditing({})}><Icon name="plus" size={14} /> Tạo mẫu lệnh</button>}
      </div>
      <div className="card-body">
        <h4 style={{ margin: '0 0 8px' }}>Thêm flow OpenFlow (switch tự học)</h4>
        {onos && <p className="small muted">Switch nối ONOS chỉ nhận flow qua ONOS (hệ thống từ chối ovs-ofctl để hai bên không cùng ghi flow): thêm luật bằng intent hoặc giao diện ONOS.</p>}
        {plain.length > 0 || !live ? (
          <form onSubmit={(e) => { e.preventDefault(); copyCmd(flowCmd) }}>
            <div className="inline-fields" style={{ marginBottom: 8 }}>
              <select className="input" style={{ width: 'auto' }} aria-label="Switch" value={sw} onChange={(e) => setFlow({ ...flow, sw: e.target.value })} disabled={!plain.length}>
                {plain.length ? plain.map((s) => <option key={s} value={s}>{nameWithTech(names, s)}</option>) : <option value="s1">s1</option>}
              </select>
              <input className="input" style={{ width: 110 }} aria-label="Độ ưu tiên" type="number" value={flow.priority} onChange={(e) => setFlow({ ...flow, priority: e.target.value })} />
              <input className="input" style={{ flex: 2, minWidth: 200 }} aria-label="Điều kiện match" value={flow.match} onChange={(e) => setFlow({ ...flow, match: e.target.value })} placeholder="ip,nw_src=...,nw_dst=..." />
              <input className="input" style={{ flex: 1, minWidth: 120 }} aria-label="Hành động" value={flow.actions} onChange={(e) => setFlow({ ...flow, actions: e.target.value })} placeholder="drop | NORMAL | output:2" />
            </div>
            <CodeBlock lines={[flowCmd]} />
            <button type="submit" className="btn btn-sm mt" disabled={!canWrite}>Sao chép lệnh</button>
          </form>
        ) : (
          <p className="small muted">Mọi switch của mạng này đang nối ONOS ({switches.length} switch).</p>
        )}
      </div>
      {templates.map((t) => (
        <div key={t.id} style={{ borderTop: '1px solid var(--border)' }}>
          <div className="card-head" style={{ borderBottom: openTpl === t.id ? undefined : 0 }}>
            <button type="button" className="btn btn-ghost btn-sm" aria-expanded={openTpl === t.id} onClick={() => setOpenTpl(openTpl === t.id ? null : t.id)}>
              {openTpl === t.id ? 'Thu gọn' : 'Dùng mẫu'}
            </button>
            <b style={{ flex: 1 }}>{t.name}</b>
            <div className="row-actions">
              <button type="button" className="icon-btn" aria-label="Sửa" title="Sửa" disabled={!canWrite} onClick={() => setEditing(t)}><Icon name="edit" size={16} /></button>
              <button type="button" className="icon-btn danger" aria-label="Xóa" title="Xóa" disabled={!canWrite} onClick={() => setConfirm(t)}><Icon name="trash" size={16} /></button>
            </div>
          </div>
          {openTpl === t.id && <UseTemplate template={t} />}
        </div>
      ))}
      {editing && <TemplateModal template={editing.id ? editing : null} onClose={() => setEditing(null)} />}
      {confirm && <ConfirmModal message={`Xóa mẫu "${confirm.name}"?`} onConfirm={() => deleteTemplate(confirm.id)} onClose={() => setConfirm(null)} />}
    </div>
  )
}

// Tình trạng mạng mô phỏng và lệnh dùng trong máy ảo
function Lab({ net, live, liveData, ctl, refreshCtl, canControl, canWrite, org, skipped, names, networkKey }) {
  const onos = liveData?.switch === 'onos'
  return (
    <div className="page">
      <div className="card" style={{ marginBottom: 16 }}>
        <RunPanel net={net} live={live} ctl={ctl} refreshCtl={refreshCtl} org={org} />
        {skipped.length > 0 && (
          <p className="small muted" style={{ margin: '0 20px 12px' }}>
            Bỏ qua: {skipped.map((s) => `${s.file} (${s.reason})`).join('; ')}
          </p>
        )}
      </div>

      {!onos && (
        <div className="card">
          <div className="card-head"><div><h2>Cài SDN controller ONOS</h2><p>Chạy trong máy ảo một lần; sau đó ONOS tự bật cùng máy ảo và netlab-agent chờ ONOS rồi mới dựng mạng.</p></div></div>
          <div className="card-body"><CodeBlock lines={SETUP} /></div>
        </div>
      )}

      {canControl && liveData && <PlugPanel network={networkKey} />}

      <ManualCommands live={liveData} names={names} canWrite={canWrite} />
    </div>
  )
}

// Trang Mạng mô phỏng
export default function LabPage() {
  const v = useNetworkView()
  if (!v.ready) return <NetworkGate view={v} />
  const { files, net } = v
  const skipped = [...(files?.skipped ?? []), ...(files?.networks.filter((n) => n.error).map((n) => ({ file: n.file, reason: n.error })) ?? [])]
  return (
    <Lab net={net} live={v.live} liveData={v.liveData} ctl={v.ctl} refreshCtl={v.refreshCtl} canControl={v.manage}
      canWrite={v.canWrite} org={v.scope.data?.org?.name} skipped={skipped} names={v.names}
      networkKey={v.isRunning ? v.key : null} />
  )
}
