import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5173, proxy: { '/api': 'http://localhost:8000' } },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/\/node_modules\/(recharts|d3-[^/]+)\//.test(id)) return 'charts-vendor'
          if (/\/node_modules\/(react|react-dom|scheduler|react-router|@remix-run)\//.test(id)) return 'react-vendor'
          if (/\/node_modules\/(axios|follow-redirects|proxy-from-env)\//.test(id)) return 'http-vendor'
          if (/\/node_modules\/@tanstack\//.test(id)) return 'query-vendor'
        },
      },
    },
  },
})
