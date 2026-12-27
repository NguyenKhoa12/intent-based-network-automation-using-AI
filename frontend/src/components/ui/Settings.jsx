import { Link } from 'react-router-dom'
import Icon from './Icon'
import '../../styles/settings.css'

// Khung trang cài đặt
export function SettingsPage({ lead, children }) {
  return (
    <div className="page">
      <div className="settings">
        <div className="settings-main">
          {lead && <p className="settings-lead">{lead}</p>}
          {children}
        </div>
      </div>
    </div>
  )
}

// Thẻ của trang cài đặt
export function Card({ title, desc, action, padded, children }) {
  return (
    <section className="card g-card">
      {action ? (
        <header className="g-card-head has-action">
          <div>
            <h2>{title}</h2>
            {desc && <p>{desc}</p>}
          </div>
          {action}
        </header>
      ) : (
        <header className="g-card-head">
          <h2>{title}</h2>
          {desc && <p>{desc}</p>}
        </header>
      )}
      {padded ? <div className="g-card-pad">{children}</div> : children}
    </section>
  )
}

// Một dòng cài đặt: icon · tên (+ mô tả) · giá trị · mũi tên hoặc nút.
export function Row({ icon, label, desc, value, to, onClick, end, tone, stack }) {
  const cls = 'g-row' + (value == null ? ' no-value' : '') + (to || onClick ? ' clickable' : '') + (stack ? ' stack' : '')
  const body = (
    <>
      <span className={'g-row-icon' + (tone ? ` ${tone}` : '')}><Icon name={icon} size={18} /></span>
      <span className="g-row-main">
        <span className="g-row-label">{label}</span>
        {desc && <span className="g-row-desc">{desc}</span>}
      </span>
      {value != null && <span className="g-row-value">{value}</span>}
      <span className="g-row-end">{end ?? ((to || onClick) && <Icon name="chevronRight" size={18} />)}</span>
    </>
  )
  if (to) return <Link className={cls} to={to}>{body}</Link>
  if (onClick) return <button type="button" className={cls} onClick={onClick}>{body}</button>
  return <div className={cls}>{body}</div>
}
