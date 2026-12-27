// VLAN đang chọn trong danh sách VLAN của switch cha
const zoneOf = (parent, value) => parent.vlans.find((z) => z.vlan === Number(value))

// Ô chọn VLAN cho máy phía sau switch mới (children: dòng giải thích ngay dưới ô)
export default function VlanField({ id, parent, value, onChange, children }) {
  return (
    <div className="field" style={{ flex: 1, minWidth: 220 }}>
      <label htmlFor={id}>VLAN cho máy phía sau</label>
      <select id={id} className="input" value={zoneOf(parent, value) ? value : ''} onChange={(e) => onChange(Number(e.target.value))} required>
        <option value="" disabled>Chọn VLAN</option>
        {parent.vlans.map((z) => <option key={z.vlan} value={z.vlan}>{z.vlan} · {z.label}</option>)}
      </select>
      {children}
    </div>
  )
}

// Dòng giải thích dưới ô VLAN: IP sẽ cấp (biết số máy), gateway phải ping được, vì sao điền sẵn hoặc không
export function VlanHint({ parent, hosts = 0, value }) {
  const zone = zoneOf(parent, value)
  const ips = zone ? zone.ips.slice(0, hosts) : []
  const note = parent.vlan_note && (!zone || zone.vlan === parent.vlan) ? parent.vlan_note : ''
  return (
    <p className="field-hint">
      {ips.length > 0 && `Cấp IP ${ips.join(', ')}. `}
      {zone && `Máy phải ping được gateway ${zone.gw} thì mới duyệt xong. `}
      {note && `${note}${zone ? '.' : ', hãy chọn VLAN.'}`}
    </p>
  )
}
