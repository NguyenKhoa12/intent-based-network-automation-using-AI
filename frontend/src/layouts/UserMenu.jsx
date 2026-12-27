import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/useAuth'
import Avatar from '../components/ui/Avatar'
import { getRoleLabel } from '../config/roles'
import './UserMenu.css'

// Nút tài khoản ở góc phải trên cùng: thông tin cá nhân, bảo mật, thông báo của tôi, giao diện
export default function UserMenu() {
  const { user, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const ref = useRef(null)

  useEffect(() => {
    if (!open) return
    const onClickOutside = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false)
    }
    const onKey = (e) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onClickOutside)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onClickOutside)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  return (
    <div className="user-menu" ref={ref}>
      <button
        type="button"
        className="user-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <Avatar username={user.username} version={user.avatar ?? null} />
        <span className="user-trigger-name">{user.fullName}</span>
        <span className={'chevron' + (open ? ' open' : '')} aria-hidden="true" />
      </button>

      {open && (
        <div className="user-popup" role="menu">
          <div className="user-popup-info">
            <Avatar username={user.username} version={user.avatar ?? null} size="md" />
            <div className="user-popup-who">
              <div className="user-popup-name">{user.fullName}</div>
              <div className="user-popup-sub">{user.username} · {getRoleLabel(user.role)}</div>
            </div>
          </div>
          {[['profile', 'Thông tin cá nhân'], ['security', 'Bảo mật'], ['appearance', 'Giao diện']].map(([k, label]) => (
            <Link key={k} to={`/account/${k}`} role="menuitem" className="user-popup-item" onClick={() => setOpen(false)}>
              {label}
            </Link>
          ))}
          <div className="user-popup-sep" role="separator" />
          <button type="button" role="menuitem" className="user-popup-item" onClick={logout}>
            Đăng xuất
          </button>
        </div>
      )}
    </div>
  )
}
