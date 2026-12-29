import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发：npm run dev，接口代理到本机后端（python -m finaudit.api）
// 打包：npm run build，输出到 web/dist，由后端直接提供，同端口访问
export default defineConfig({
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 18721,
    proxy: { '/api': 'http://127.0.0.1:18720' },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1500,
    rolldownOptions: {
      output: {
        codeSplitting: { groups: [{ name: 'element-plus', test: /node_modules[\\/](element-plus|@element-plus)/ }] },
      },
    },
  },
})
