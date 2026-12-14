import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(moduleId) {
          if (/\/node_modules\/(react|react-dom|scheduler)\//.test(moduleId)) return "react";
          if (moduleId.includes("/node_modules/recharts/")) return "charts";
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8775",
        changeOrigin: false,
      },
    },
  },
});
