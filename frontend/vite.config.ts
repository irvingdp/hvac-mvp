import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 開發時 /api 代理到本機 compose 的 Caddy（http://localhost:8080）
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": { target: "http://localhost:8080", changeOrigin: true } } },
});
