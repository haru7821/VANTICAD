import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 백엔드(uvicorn)와 같은 오리진에서 서빙되므로 API 경로는 항상 상대경로 /api 를 쓴다.
// 개발 중(vite dev)에만 프록시로 8000번을 바라본다.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
    assetsDir: "assets",
    sourcemap: false,
    chunkSizeWarningLimit: 900,
  },
});
