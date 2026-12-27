import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const VM_URL = 'http://192.168.14.136:8000'

export default defineConfig({
  plugins: [react()],
  define: { 'import.meta.env.VITE_VM_HOST': JSON.stringify(new URL(VM_URL).hostname) },
  server: {
    proxy: { '/api': VM_URL },
  },
})
