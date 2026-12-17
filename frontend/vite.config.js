import { defineConfig, loadEnv } from 'vite';
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import react from '@vitejs/plugin-react';

let apiBase, headerPath;
export default defineConfig({
  plugins: [react(), {
    name: 'school-api-csp',
    apply: 'build',
    configResolved(config) {
      headerPath = resolve(config.root, config.build.outDir, '_headers');
      apiBase = loadEnv(config.mode, config.root).VITE_API_URL || '/api/v1';
    },
    writeBundle() {
      const api = apiBase;
      if (/^\/(?!\/)/.test(api)) return;
      const url = new URL(api);
      if (url.protocol !== 'https:' || url.username || url.password) {
        throw new Error('Production API must use HTTPS or a same-origin path.');
      }
      const headers = readFileSync('public/_headers', 'utf8');
      writeFileSync(headerPath, headers.replace("connect-src 'self';", "connect-src 'self' " + url.origin + ";"));
    },
  }],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          if (/[/\\](?:@reduxjs|redux|immer|reselect|react-redux|redux-thunk)[/\\]/.test(id)) return 'chart-state';
          if (id.includes('/decimal.js-light/') || id.includes('/es-toolkit/')) return 'chart-utils';
          if (id.includes('recharts')) {
            return 'charts';
          }
          if (id.includes('d3-') || id.includes('victory-vendor')) {
            return 'charts-d3';
          }
          if (id.includes('lucide-react')) {
            return 'icons';
          }
          if (id.includes('axios')) {
            return 'http';
          }
          return undefined;
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/test/setup.js',
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
});
