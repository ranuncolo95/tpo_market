import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // la 8000 su questa macchina è spesso occupata da un altro progetto
      '/api': process.env.VITE_API_TARGET ?? 'http://127.0.0.1:8765',
    },
  },
})
