import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import { fileURLToPath, URL } from 'node:url';

export default defineConfig({
  plugins: [vue()],
  base: '/mock/mock_server/',
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  build: {
    chunkSizeWarningLimit: 5000,
    rollupOptions: {
      output: {
        // 将 Monaco Editor 的 worker 文件单独输出到 monaco/ 目录
        assetFileNames: (assetInfo) => {
          if (assetInfo.name && assetInfo.name.includes('monaco')) {
            return 'assets/monaco/[name]-[hash][extname]';
          }
          return 'assets/[name]-[hash][extname]';
        },
      },
    },
  },
  worker: {
    format: 'es',
    rollupOptions: {
      output: {
        // Monaco Editor 的 worker 文件统一输出到 assets/monaco/ 目录（本地化）
        entryFileNames: 'assets/monaco/[name]-[hash].js',
      },
    },
  },
  optimizeDeps: {
    include: ['monaco-editor'],
  },
});
