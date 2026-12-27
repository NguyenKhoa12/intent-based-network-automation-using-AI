import { useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../../auth/useAuth'
import { SITE_NAME } from '../../config/site'
import { brandingUrl } from '../../api/branding'
import { useBranding } from '../../data/branding'
import BrandMark from '../../components/ui/BrandMark'
import Icon from '../../components/ui/Icon'
import TopologyGraphic from './TopologyGraphic'
import './LoginPage.css'

// Trang đăng nhập
export default function LoginPage() {
  const { login } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const redirectTo = location.state?.from || '/'
  const { cover, title, text } = useBranding()

  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      await login(username.trim(), password)
      navigate(redirectTo, { replace: true })
    } catch (err) {
      setError(err.message)
      setLoading(false)
    }
  }

  return (
    <div className="login">
      <section className={'login-visual' + (cover ? ' has-cover' : '') + (title || text ? '' : ' no-text')} aria-hidden="true"
        style={cover ? { backgroundImage: `url(${brandingUrl('cover', cover)})` } : undefined}>
        <div className="login-brand"><BrandMark />{SITE_NAME}</div>
        {cover ? <div className="login-visual-fill" /> : <TopologyGraphic />}
        {(title || text) && (
          <div className="login-visual-text">
            {title && <h2>{title}</h2>}
            {text && <p>{text}</p>}
          </div>
        )}
      </section>

      <section className="login-panel">
        <form className="login-form" onSubmit={handleSubmit}>
          <h1>Đăng nhập</h1>

          <label htmlFor="username">Tên đăng nhập</label>
          <input
            id="username"
            type="text"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            autoFocus
          />

          <label htmlFor="password">Mật khẩu</label>
          <div className="login-password">
            <input
              id="password"
              type={showPassword ? 'text' : 'password'}
              autoComplete="current-password"
              autoCapitalize="none"
              spellCheck={false}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
            <button
              type="button"
              className="login-eye"
              aria-label={showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}
              title={showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}
              aria-controls="password"
              onClick={() => setShowPassword((v) => !v)}
            >
              <Icon name={showPassword ? 'eyeOff' : 'eye'} size={18} />
            </button>
          </div>

          {error && <p className="login-error" role="alert">{error}</p>}

          <button className="btn" type="submit" disabled={loading}>
            {loading ? 'Đang đăng nhập...' : 'Đăng nhập'}
          </button>
        </form>
      </section>
    </div>
  )
}
