import { useId, useState } from 'react'
import Icon from './Icon'

// Khối thu gọn: mặc định chỉ hiện dòng tiêu đề, bấm vào mới trượt ra nội dung
export default function Fold({ title, meta, children }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  return (
    <section className={'fold' + (open ? ' open' : '')}>
      <button type="button" className="fold-head" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        <Icon name="chevronRight" size={16} />
        <span className="fold-title">{title}</span>
        {meta && <span className="fold-meta">{meta}</span>}
      </button>
      <div id={id} className="fold-body">
        <div className="fold-clip"><div className="fold-pad">{children}</div></div>
      </div>
    </section>
  )
}
