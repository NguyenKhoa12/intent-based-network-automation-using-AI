import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import './styles/index.css'
import './styles/features.css'
import App from './App.jsx'
import AuthProvider from './auth/AuthProvider.jsx'
import { applyTheme, getStoredTheme, watchSystemTheme } from './theme/theme.js'

applyTheme(getStoredTheme())
watchSystemTheme()

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
