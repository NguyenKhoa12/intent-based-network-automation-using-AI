import { useState } from 'react'
import { Link, Outlet, useLocation } from 'react-router-dom'
import { pageTitle, SITE_NAME } from '../config/site'
import BrandMark from '../components/ui/BrandMark'
import Icon from '../components/ui/Icon'
import UserMenu from './UserMenu'
import ScopePicker from './ScopePicker'
import ConfirmGate from '../components/ui/ConfirmGate'
import Toaster from '../components/ui/Toaster'
import { useStore } from '../data/store'
import { useAlertWatcher } from '../data/useAlertWatcher'
import { liveDataLinks, useLive } from '../api/useLive'
import { toggleTheme, useTheme } from '../theme/theme'
import NavMenu from './NavMenu'
import './AppLayout.css'

const COLLAPSE_KEY = 'app_sidebar_collapsed'
// Thanh menu có đang thu gọn không (đọc từ trình duyệt)
function readCollapsed() {
  try {
    return localStorage.getItem(COLLAPSE_KEY) === '1'
  } catch {
    return false
  }
}
// Màn hình hẹp kiểu điện thoại
const isMobile = () => window.matchMedia('(max-width: 900px)').matches

// Khung ứng dụng: menu trái, thanh trên, nội dung
export default function AppLayout() {
  const [navOpen, setNavOpen] = useState(false)
  const [collapsed, setCollapsed] = useState(readCollapsed)
  const closeNav = () => setNavOpen(false)
  const toggleCollapsed = () => {
    const next = !collapsed
    setCollapsed(next)
    try {
      localStorage.setItem(COLLAPSE_KEY, next ? '1' : '0')
    } catch {
    }
  }
  const onMenuButton = () => (isMobile() ? setNavOpen(true) : toggleCollapsed())
  const { pathname } = useLocation()
  const summary = useStore((s) => s.alertSummary)
  const dark = useTheme() === 'dark'

  useAlertWatcher()

  const live = useLive()
  const liveLinks = liveDataLinks(live)
  const linksDown = liveLinks.filter((l) => l.up === false).length

  const openAlerts = summary?.open ?? 0
  const maint = summary?.maintenance
  const waiting = summary?.approvals?.count ?? 0
  const title = pageTitle(pathname)

  return (
    <div className={'shell' + (collapsed ? ' collapsed' : '')}>
      <aside className={'sidebar' + (navOpen ? ' open' : '')}>
        <div className="sidebar-brand">
          <BrandMark />
          <span className="brand-name">{SITE_NAME}</span>
        </div>

        <NavMenu counts={{ alerts: openAlerts, approvals: waiting }} iconOnly={collapsed && !isMobile()} onNavigate={closeNav} />

        <div className="sidebar-foot">
          <button type="button" className="collapse-btn" onClick={toggleCollapsed} aria-expanded={!collapsed} title={collapsed ? 'Mở rộng menu' : 'Thu gọn menu'}>
            <Icon name={collapsed ? 'chevronsRight' : 'chevronsLeft'} />
            <span>Thu gọn menu</span>
          </button>
        </div>
      </aside>

      {navOpen && <div className="backdrop" onClick={closeNav} />}

      <div className="main">
        <header className="topbar">
          <button type="button" className="menu-btn" aria-label={collapsed ? 'Mở rộng menu' : 'Thu gọn / mở menu'} title="Thu gọn / mở rộng menu" onClick={onMenuButton}>
            <Icon name="menu" size={20} />
          </button>
          <h1 className="topbar-title">
            {title.group && <span className="topbar-crumb">{title.group}</span>}
            <span className="topbar-name">{title.label}</span>
          </h1>
          <ScopePicker />
          {live != null && (
            <Link
              to="/system/lab"
              className="live-net"
              title={live.running ? `Mạng đang chạy: ${live.label ?? live.name} — Hệ thống › Mạng mô phỏng` : 'Mạng mô phỏng chưa chạy (netlab-agent đang dựng mạng hoặc dựng lỗi) — xem Hệ thống › Mạng mô phỏng'}
            >
              <span className={'dot ' + (!live.running ? '' : linksDown ? 'dot-warn' : 'dot-up')} />
              {live.running ? (
                <>
                  <span className="live-net-name">{live.label ?? live.name}</span>
                  <span className="live-net-meta">{linksDown ? `${linksDown}/${liveLinks.length} liên kết mất` : `${liveLinks.length} liên kết lên`}</span>
                </>
              ) : (
                <span>Chưa chạy mạng</span>
              )}
            </Link>
          )}
          <button
            type="button"
            className="topbar-btn theme-btn"
            onClick={toggleTheme}
            aria-label={dark ? 'Chuyển sang giao diện sáng' : 'Chuyển sang giao diện tối'}
            title={dark ? 'Giao diện sáng' : 'Giao diện tối'}
          >
            <Icon name={dark ? 'sun' : 'moon'} size={20} />
          </button>
          {maint && (
            <Link to="/changes/maintenance" className="badge badge-warning maint-pill" title={`Lịch bảo trì: ${maint.reason}`}>
              <Icon name="settings" size={14} /> Đang bảo trì
            </Link>
          )}
          {waiting > 0 && (
            <Link to="/changes/requests" className="badge badge-warning maint-pill" title={`Mới nhất: #${summary.approvals.last.id} của ${summary.approvals.last.username}, ${summary.approvals.last.summary}`}>
              <Icon name="check" size={14} /> {waiting} yêu cầu chờ duyệt
            </Link>
          )}
          <Link to="/monitor/alerts" className="topbar-btn bell" aria-label={`Cảnh báo chưa xử lý: ${openAlerts}`} title={`Cảnh báo chưa xử lý${summary ? ` (${summary.unacked} chưa ai xác nhận)` : ''}`}>
            <Icon name="bell" size={20} />
            {openAlerts > 0 && <span className="bell-dot">{openAlerts > 99 ? '99+' : openAlerts}</span>}
          </Link>
          <UserMenu />
        </header>
        <main className="content">
          <Outlet />
        </main>
      </div>
      <ConfirmGate />
      <Toaster />
    </div>
  )
}
