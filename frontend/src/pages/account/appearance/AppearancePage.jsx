import Icon from '../../../components/ui/Icon'
import { setTheme, useThemePref } from '../../../theme/theme'
import { Card, SettingsPage } from '../../../components/ui/Settings'

const THEMES = [
  ['light', 'Sáng', 'sun'],
  ['dark', 'Tối', 'moon'],
  ['system', 'Theo hệ thống', 'monitor'],
]

// Hình thu nhỏ của giao diện để chọn (màu cố định, không đổi theo giao diện đang dùng)
function ThemePreview({ mode }) {
  const screen = (m) => (
    <span className={`pv pv-${m}`}>
      <span className="pv-side" />
      <span className="pv-top" />
      <span className="pv-card" />
      <span className="pv-card pv-card-2" />
      <span className="pv-btn" />
    </span>
  )
  return (
    <span className={`theme-preview${mode === 'system' ? ' split' : ''}`} aria-hidden="true">
      {mode === 'system' ? <>{screen('light')}{screen('dark')}</> : screen(mode)}
    </span>
  )
}

// Chọn chủ đề sáng / tối / theo hệ thống
function AppearanceSection() {
  const pref = useThemePref()
  return (
    <Card title="Chủ đề" desc="Lưu trên trình duyệt này. Đổi nhanh bằng nút mặt trời / mặt trăng cạnh chuông thông báo.">
      <div className="theme-options" role="radiogroup" aria-label="Chủ đề giao diện">
        {THEMES.map(([k, label, icon]) => (
          <button key={k} type="button" role="radio" aria-checked={pref === k} className={'theme-option' + (pref === k ? ' on' : '')} onClick={() => setTheme(k)}>
            <ThemePreview mode={k} />
            <span className="theme-option-label">
              <span className="radio" aria-hidden="true" />
              <Icon name={icon} size={16} />
              {label}
            </span>
          </button>
        ))}
      </div>
    </Card>
  )
}

// Trang Giao diện
export default function AppearancePage() {
  return (
    <SettingsPage lead="Giao diện sáng, tối hoặc theo hệ thống">
      <AppearanceSection />
    </SettingsPage>
  )
}
