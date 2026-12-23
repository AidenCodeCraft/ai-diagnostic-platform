import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

export default defineConfig({
  plugins: [vue()],
  build: {
    rollupOptions: {
      output: {
        // 稳定依赖独立缓存：业务代码发版时 Vue 生态依赖不必重新下载。
        manualChunks(id) {
          const file = id.replace(/\\/g, '/')
          if (!file.includes('/node_modules/')) return undefined
          if (/\/node_modules\/(?:vue|vue-router|pinia|vue-i18n|@vue\/|@intlify\/)/.test(file)) {
            return 'vue-vendor'
          }
          if (/\/node_modules\/axios\//.test(file)) {
            return 'http-vendor'
          }
          return undefined
        },
      },
    },
  },
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 3000,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
