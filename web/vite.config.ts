import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    license: { fileName: 'assets/licenses.md' },
    rolldownOptions: {
      output: { codeSplitting: { groups: [{ name: 'charts', test: /lightweight-charts|fancy-canvas/ }] } },
    },
  },
})
