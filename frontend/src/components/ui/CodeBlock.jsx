import Icon from './Icon'
import { toast } from './toast'

// Khối lệnh/cấu hình: dòng bắt đầu bằng # hiện màu nhạt; có nút sao chép
export default function CodeBlock({ lines }) {
  const text = lines.join('\n')
  const copy = () =>
    navigator.clipboard
      ?.writeText(text)
      .then(() => toast('Đã sao chép'))
      .catch(() => toast('Trình duyệt không cho sao chép', 'error'))

  return (
    <div className="code-wrap">
      <pre className="code">
        {lines.map((l, i) => (
          <div key={i} className={l.trimStart().startsWith('#') ? 'c' : undefined}>{l || ' '}</div>
        ))}
      </pre>
      <button type="button" className="icon-btn copy-btn" aria-label="Sao chép" title="Sao chép" onClick={copy}>
        <Icon name="copy" size={15} />
      </button>
    </div>
  )
}
