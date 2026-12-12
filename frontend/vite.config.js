import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  // Relative base: GitHub Pages serves under /oss-contribution-radar/ subpath;
  // absolute '/' asset URLs 404 there and the page renders blank. './' also
  // works when the Go backend serves dist/ at its root.
  base: './',
  server: {
    proxy: {
      '/api': 'http://localhost:8080',
    },
  },
  preview: {
    proxy: {
      '/api': 'http://localhost:8080',
    },
  },
});
