import { SEVERITY_BADGE } from '../../api/intents'

// Danh sách lệch cấu hình kèm mức độ
export default function DriftList({ items }) {
  if (!items?.length) return null
  return (
    <ul className="drift-list">
      {items.map((d) => (
        <li key={`${d.kind}-${d.port ?? d.switch ?? d.host ?? d.name}-${d.match ?? ''}`}>
          <span className={'badge ' + (SEVERITY_BADGE[d.severity] ?? '')}>{d.severity_label}</span> {d.text}
        </li>
      ))}
    </ul>
  )
}
