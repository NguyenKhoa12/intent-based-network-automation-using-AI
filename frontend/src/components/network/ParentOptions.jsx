// Nhóm switch cha theo chi nhánh cho ô chọn
export default function ParentOptions({ parents }) {
  const groups = new Map()
  parents.forEach((p) => {
    const k = p.site ?? 'Dùng chung'
    groups.set(k, [...(groups.get(k) ?? []), p])
  })
  return [...groups.entries()].map(([site, list]) => (
    <optgroup key={site} label={site}>
      {list.map((p) => <option key={p.id} value={p.id}>{p.id}{p.label !== p.id ? ` · ${p.label}` : ''}</option>)}
    </optgroup>
  ))
}
