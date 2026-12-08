/// <reference types="vitest" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// In development the API is proxied, so the browser talks to one origin.
const api = process.env.VITE_API_PROXY || 'http://localhost:8000';

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, host: true, proxy: { '/api': api, '/metrics': api } },
  preview: { port: 4173, host: true, proxy: { '/api': api } },
  test: { environment: 'jsdom', globals: true, setupFiles: './src/test-setup.ts', css: false },
});
