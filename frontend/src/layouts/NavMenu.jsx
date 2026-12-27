import { useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import Icon from '../components/ui/Icon'
import { useAuth } from '../auth/useAuth'
import { findNav, NAV, navHref } from '../config/site'

const FLY_ROW = 34
const FLY_HEAD = 40
const FLY_DELAY = 140

// Vị trí bảng nổi cạnh một mục khi menu thu gọn, không tràn khỏi đáy màn hình
function flyPlace(el, rows) {
  const r = el.getBoundingClientRect()
  const height = FLY_HEAD + rows * FLY_ROW + 12
  return { top: Math.max(8, Math.min(r.top, window.innerHeight - height - 8)), left: r.right + 6 }
}

// Menu trái: nhóm mở kiểu accordion (một nhóm một lúc); thu gọn thì rê chuột / bấm biểu tượng hiện bảng nổi các mục con
export default function NavMenu({ counts, iconOnly, onNavigate }) {
  const { pathname, search } = useLocation()
  const cur = findNav(pathname)
  const curGroup = cur?.group?.label ?? null
  const [pick, setPick] = useState(null)
  const [fly, setFly] = useState(null)
  const timer = useRef(null)
  const triggers = useRef({})
  const { user } = useAuth()
  const itemsOf = (e) => e.items?.filter((it) => !it.role || it.role === user?.role)
  const countOf = (it) => (it.count ? counts[it.count] ?? 0 : 0)
  const openLabel = pick && pick.at === curGroup ? pick.label : curGroup

  const toggle = (g) => setPick({ label: openLabel === g.label ? null : g.label, at: curGroup })
  const keep = () => clearTimeout(timer.current)
  const show = (e, el) => {
    keep()
    setFly({ entry: e, ...flyPlace(el, itemsOf(e)?.length ?? 0) })
  }
  const hide = () => {
    keep()
    timer.current = setTimeout(() => setFly(null), FLY_DELAY)
  }
  const close = (focusBack) => {
    keep()
    if (focusBack && fly) triggers.current[fly.entry.label]?.focus()
    setFly(null)
  }
  const go = () => {
    close(false)
    onNavigate?.()
  }
  const onFlyKey = (ev) => {
    if (ev.key === 'Escape') {
      ev.preventDefault()
      close(true)
    }
  }
  const onFlyBlur = (ev) => {
    if (!ev.currentTarget.contains(ev.relatedTarget) && ev.relatedTarget !== triggers.current[fly?.entry.label]) close(false)
  }
  const openFromKey = (e, ev) => {
    if (ev.key === 'ArrowRight' || ev.key === 'Enter' || ev.key === ' ') {
      ev.preventDefault()
      show(e, ev.currentTarget)
      requestAnimationFrame(() => document.querySelector('.nav-flyout a')?.focus())
    } else if (ev.key === 'Escape') {
      close(false)
    }
  }

  if (iconOnly) {
    return (
      <nav className="sidebar-nav" aria-label="Menu chính" onScroll={() => close(false)}>
        {NAV.map((e) => {
          const active = e.items ? cur?.group === e : cur?.item === e
          const total = e.items ? itemsOf(e).reduce((n, it) => n + countOf(it), 0) : 0
          const hover = { onMouseEnter: (ev) => show(e, ev.currentTarget), onMouseLeave: hide }
          const badge = total > 0 && <span className="nav-count">{total}</span>
          if (!e.items) {
            return (
              <Link key={e.label} to={navHref(e, search)} onClick={go} aria-label={e.label} {...hover}
                ref={(el) => { triggers.current[e.label] = el }} onFocus={(ev) => show(e, ev.currentTarget)} onBlur={hide}
                className={'nav-link nav-icon' + (active ? ' active' : '')} aria-current={active ? 'page' : undefined}>
                <Icon name={e.icon} size={20} />
              </Link>
            )
          }
          const opened = fly?.entry === e
          return (
            <button key={e.label} type="button" aria-label={e.label} aria-haspopup="menu" aria-expanded={opened} {...hover}
              ref={(el) => { triggers.current[e.label] = el }}
              className={'nav-link nav-icon' + (active ? ' active' : '') + (opened ? ' flying' : '')}
              onClick={(ev) => show(e, ev.currentTarget)} onKeyDown={(ev) => openFromKey(e, ev)}>
              <Icon name={e.icon} size={20} />
              {badge}
            </button>
          )
        })}
        {fly && (
          <div className={'nav-flyout' + (fly.entry.items ? '' : ' tip')} style={{ top: fly.top, left: fly.left }}
            role={fly.entry.items ? 'menu' : 'tooltip'} aria-label={fly.entry.label}
            onMouseEnter={keep} onMouseLeave={hide} onKeyDown={onFlyKey} onBlur={onFlyBlur}>
            <div className="nav-flyout-head">{fly.entry.label}</div>
            {itemsOf(fly.entry)?.map((it) => {
              const on = cur?.item === it
              const c = countOf(it)
              return (
                <Link key={it.label} role="menuitem" to={navHref(it, search)} onClick={go}
                  className={'nav-link nav-fly-link' + (on ? ' active' : '')} aria-current={on ? 'page' : undefined}>
                  <span>{it.label}</span>
                  {c > 0 && <span className="nav-count">{c}</span>}
                </Link>
              )
            })}
          </div>
        )}
      </nav>
    )
  }

  return (
    <nav className="sidebar-nav" aria-label="Menu chính">
      {NAV.map((e) => {
        if (!e.items) {
          const on = cur?.item === e
          return (
            <Link key={e.label} to={navHref(e, search)} onClick={onNavigate}
              className={'nav-link' + (on ? ' active' : '')} aria-current={on ? 'page' : undefined}>
              <Icon name={e.icon} />
              <span>{e.label}</span>
            </Link>
          )
        }
        const active = cur?.group === e
        const total = itemsOf(e).reduce((n, it) => n + countOf(it), 0)
        const opened = openLabel === e.label
        const subId = 'nav-sub-' + NAV.indexOf(e)
        return (
          <div key={e.label} className={'nav-group' + (opened ? ' open' : '')}>
            <button type="button" className={'nav-group-head' + (active ? ' has-active' : '')}
              aria-expanded={opened} aria-controls={subId} onClick={() => toggle(e)}>
              <Icon name={e.icon} />
              <span>{e.label}</span>
              {!opened && total > 0 && <span className="nav-count">{total}</span>}
              <span className="nav-chev" aria-hidden="true"><Icon name="chevronRight" size={14} /></span>
            </button>
            <div className="nav-sub-wrap" id={subId} inert={!opened}>
              <div className="nav-sub">
                {itemsOf(e).map((it) => {
                  const on = cur?.item === it
                  const c = countOf(it)
                  return (
                    <Link key={it.label} to={navHref(it, search)} onClick={onNavigate}
                      className={'nav-link nav-sub-link' + (on ? ' active' : '')} aria-current={on ? 'page' : undefined}>
                      <span>{it.label}</span>
                      {c > 0 && <span className="nav-count">{c}</span>}
                    </Link>
                  )
                })}
              </div>
            </div>
          </div>
        )
      })}
    </nav>
  )
}
