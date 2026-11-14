import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 端口与后端地址可由环境变量覆盖（start.sh 会自动分配空闲端口）
export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.VITE_PORT) || 5173,
    proxy: { '/api': process.env.VITE_API_TARGET || 'http://localhost:8000' },
  },
  preview: {
    port: Number(process.env.VITE_PORT) || 4173,
    proxy: { '/api': process.env.VITE_API_TARGET || 'http://localhost:8000' },
  },
})
