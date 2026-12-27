import { hostSort } from '../../utils/lan'

const RESERVED = 10
// Số máy tối đa của dải /p
const capacity = (p) => Math.max(0, 2 ** (32 - p) - 2 - RESERVED)
// Prefix nhỏ nhất đủ chứa n máy
const prefixFor = (n) => [29, 28, 27, 26, 25, 24, 23, 22, 21, 20, 19, 18, 17, 16].find((p) => capacity(p) >= n)

// Dòng gợi ý dưới ô Dải IP: dải nhỏ nhất đủ chỗ cho số host; dải đang nhập thiếu chỗ thì nói rõ thiếu bao nhiêu
function subnetHint(subnet, members) {
  if (!members) return null
  const p = prefixFor(members)
  if (p == null) return `${members} host: vượt cỡ dải lớn nhất cho phép (/16).`
  const typed = /\/(\d{1,2})$/.exec(subnet.trim())?.[1]
  if (typed && Number(typed) >= 16 && Number(typed) <= 29 && capacity(Number(typed)) < members) {
    return `Dải /${typed} chỉ có ${capacity(Number(typed))} địa chỉ cho host, cần ${members}: dùng từ /${p} trở xuống.`
  }
  return `${members} host: dải nhỏ nhất đủ chỗ là /${p} (${capacity(p)} địa chỉ cho host; .1–.10 dành cho thiết bị mạng).`
}

// Form tạo LAN: tên, dải IP, VLAN, máy, switch
export function LanForm({ value: f, onChange, hosts, switches, idPrefix = 'lan' }) {
  const set = (k) => (e) => onChange({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })
  const toggle = (h) => onChange({ ...f, hosts: f.hosts.includes(h) ? f.hosts.filter((x) => x !== h) : [...f.hosts, h] })
  const list = [...new Set([...hosts, ...f.hosts])].sort(hostSort)
  const n = Number(f.newHosts) || 0
  const swList = switches.length ? switches : f.switch ? [f.switch] : []
  const sizeHint = subnetHint(f.subnet, f.hosts.length + n)

  return (
    <div className="form-grid">
      <div className="field">
        <label htmlFor={`${idPrefix}-name`}>Tên LAN (viết liền)</label>
        <input id={`${idPrefix}-name`} className="input" value={f.name} onChange={(e) => onChange({ ...f, name: e.target.value.trim() })} placeholder="KeToan" autoFocus />
      </div>
      <div className="field">
        <label htmlFor={`${idPrefix}-subnet`}>Dải IP</label>
        <input id={`${idPrefix}-subnet`} className="input" value={f.subnet} onChange={(e) => onChange({ ...f, subnet: e.target.value.trim() })} placeholder="10.1.20.0/24" />
        {sizeHint && <span className="field-hint">{sizeHint}</span>}
      </div>
      <div className="field">
        <label htmlFor={`${idPrefix}-vlan`}>VLAN ID (để trống: tự chọn)</label>
        <input id={`${idPrefix}-vlan`} className="input" type="number" min="2" max="4094" value={f.vlanId} onChange={set('vlanId')} placeholder="tự chọn" />
      </div>
      <div className="field">
        <label htmlFor={`${idPrefix}-new`}>Số host mới tạo thêm</label>
        <input id={`${idPrefix}-new`} className="input" type="number" min="0" max="50" value={f.newHosts} onChange={set('newHosts')} />
      </div>
      <div className="field full">
        <label>Host có sẵn đưa vào LAN (sẽ đổi IP sang dải mới)</label>
        <div className="chips">
          {list.map((h) => (
            <button type="button" key={h} className={'chip' + (f.hosts.includes(h) ? ' on' : '')} aria-pressed={f.hosts.includes(h)} onClick={() => toggle(h)}>{h}</button>
          ))}
          {list.length === 0 && <span className="muted small">Chưa có mạng đang chạy.</span>}
        </div>
      </div>
      {n > 0 && (
        <>
          <div className="field">
            <label className="check-label">
              <input type="checkbox" checked={f.newSwitch} onChange={set('newSwitch')} /> Tạo switch mới cho LAN
            </label>
            <span className="field-hint">{f.newSwitch ? 'Host mới nối vào switch mới; switch mới nối lên switch bên cạnh.' : 'Host mới nối thẳng vào switch bên cạnh.'}</span>
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-sw`}>{f.newSwitch ? 'Switch mới nối lên' : 'Host mới nối vào switch'}</label>
            <select id={`${idPrefix}-sw`} className="input" value={f.switch} onChange={set('switch')}>
              <option value="">Chọn switch</option>
              {swList.map((s) => <option key={s}>{s}</option>)}
            </select>
          </div>
        </>
      )}
    </div>
  )
}
