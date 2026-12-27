import { useCallback, useEffect, useState } from 'react'
import { AuthContext } from './AuthContext'
import * as authService from './authService'
import { getMe } from '../api/nms'

const REFRESH_MS = 60000

// Cung cấp trạng thái đăng nhập cho ứng dụng
export default function AuthProvider({ children }) {
  const [user, setUser] = useState(() => authService.getStoredUser())

  const refresh = useCallback(async () => {
    if (!authService.getToken()) return
    try {
      const me = await getMe()
      authService.setStoredUser(me)
      setUser(me)
    } catch {
    }
  }, [])

  useEffect(() => {
    if (!user) return undefined
    let alive = true
    const run = () =>
      getMe().then(
        (me) => {
          if (!alive) return
          authService.setStoredUser(me)
          setUser(me)
        },
        () => {},
      )
    run()
    const t = setInterval(run, REFRESH_MS)
    return () => {
      alive = false
      clearInterval(t)
    }
  }, [user?.username]) // eslint-disable-line react-hooks/exhaustive-deps

  const login = async (username, password) => {
    const loggedIn = await authService.login(username, password)
    setUser(loggedIn)
  }

  const logout = () => {
    authService.logoutServer()
    setUser(null)
  }

  return (
    <AuthContext.Provider value={{ user, login, logout, refresh }}>
      {children}
    </AuthContext.Provider>
  )
}
