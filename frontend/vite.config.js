import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      input: 'index.html',
    },
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': 'http://127.0.0.1:8765',
      '/chat': 'http://127.0.0.1:8765',
      '/request-chat': 'http://127.0.0.1:8765',
      '/request-callback': 'http://127.0.0.1:8765',
      '/call-status': 'http://127.0.0.1:8765',
    },
  },
})
