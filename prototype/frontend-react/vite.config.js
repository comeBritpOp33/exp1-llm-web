import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 构建产物挂到后端 /app，故 base 用相对路径；开发时把 /api 代理到 8000
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
});
