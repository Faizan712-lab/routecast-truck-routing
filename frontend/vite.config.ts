import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // MapLibre ships the renderer and its inline WebGL worker as one module.
    chunkSizeWarningLimit: 1150,
    rollupOptions: { output: { manualChunks: { maplibre: ['maplibre-gl'] } } },
  },
})
