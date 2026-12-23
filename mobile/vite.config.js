import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { VitePWA } from 'vite-plugin-pwa'
import { fileURLToPath } from 'node:url'

// Built into app/mobile and served by FastAPI at /m (same origin as the API, so no CORS needed).
export default defineConfig({
  base: '/m/',
  build: {
    outDir: fileURLToPath(new URL('../app/mobile', import.meta.url)),
    emptyOutDir: true,
  },
  server: {
    // `npm run dev` on :5173 proxies the API to the local backend
    proxy: { '/api': 'http://127.0.0.1:8000', '/uploads': 'http://127.0.0.1:8000' },
  },
  plugins: [
    react(),
    VitePWA({
      registerType: 'autoUpdate',
      scope: '/m/',
      includeAssets: ['icon.svg', 'apple-touch-icon.png'],
      manifest: {
        name: 'SuuLink Voucher Wifi',
        short_name: 'SuuLink',
        description: 'Manage hotspot vouchers, sessions and routers from your phone.',
        start_url: '/m/',
        scope: '/m/',
        display: 'standalone',
        orientation: 'portrait',
        background_color: '#0b1220',
        theme_color: '#0b1220',
        icons: [
          { src: 'icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: 'icon-512.png', sizes: '512x512', type: 'image/png' },
          { src: 'icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
      },
      workbox: {
        // Cache only the app shell; API data is always fetched live.
        navigateFallback: '/m/index.html',
        navigateFallbackAllowlist: [/^\/m\//],
        globPatterns: ['**/*.{js,css,html,svg,png}'],
      },
    }),
  ],
})
