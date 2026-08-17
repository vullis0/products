import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

// https://vite.dev/config/
export default defineConfig({
  plugins: [vue()],
  resolve: {
    // @ 指向 src，配合 import { x } from '@/mock/...'
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  // 相对路径：落根无子路径前缀（asteam 预览前门反代约束）
  base: './',
  server: {
    host: '0.0.0.0',
    port: Number(process.env.PORT) || 5173,
  },
  preview: {
    host: '0.0.0.0',
    port: Number(process.env.PORT) || 5173,
  },
})
