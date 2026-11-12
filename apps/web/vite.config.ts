import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// dev 时把 /api 与 /ws 代理到 server（`uv run uvicorn sec_server.main:app --reload`）
export default defineConfig({
  plugins: [react()],
  build: {
    // `react-markdown` + `remark-gfm` 约 150 KB(gzip)，单独成块：
    // 首屏（侧栏 / 会话页）不必等它，对话页也是命中缓存。
    rollupOptions: {
      output: {
        manualChunks: {
          markdown: ["react-markdown", "remark-gfm"],
        },
      },
    },
  },
  // `vite preview` 也带反代 —— 用它验证构建产物时同样能连 API
  preview: {
    port: 5199,
    proxy: {
      "/api": { target: "http://127.0.0.1:8126", changeOrigin: true },
      "/ws": { target: "ws://127.0.0.1:8126", ws: true },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8126", changeOrigin: true },
      "/ws": { target: "ws://127.0.0.1:8126", ws: true },
    },
  },
});
