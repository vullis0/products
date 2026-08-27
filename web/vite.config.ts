import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// base './' → assets load correctly whether served at / or under the asteam
// preview subpath /p/<project>/<port>/. All API calls are relative too.
export default defineConfig({
  plugins: [react()],
  base: './',
  build: {
    outDir: '../app/web_dist',
    emptyOutDir: true,
    rollupOptions: {
      output: {
        // split the big/rarely-changing vendors into their own cacheable chunks
        manualChunks: {
          react: ['react', 'react-dom'],
          katex: ['katex'],
        },
      },
    },
  },
  server: {
    port: 5300,
    // dev proxy so fetch('api/...') hits the FastAPI backend on 8800
    proxy: {
      '/api': 'http://127.0.0.1:8800'
    }
  }
})
