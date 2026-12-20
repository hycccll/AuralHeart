import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri 要求固定端口，否则 devUrl 对不上；host 固定回环地址。
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: {
    host: "127.0.0.1",
    port: 1420,
    strictPort: true,
    watch: {
      // src-tauri 由 Rust 侧监听，避免前端 watcher 反复重启
      // .webview2 是 WebView2 用户数据目录（T0-4），其中 SQLite 文件被运行时锁定，
      // watcher 扫描会报 EBUSY 并让 beforeDevCommand 非零退出（T0-4c）。
      ignored: [
        "**/src-tauri/**",
        "**/.webview2/**",
        // apply_patch/Prettier 等写文件时的临时目录会被 Vite watcher 拿到 EBUSY
        "**/.*.tmpdir/**",
        "**/*.tmpdir/**",
      ],
    },
  },
  envPrefix: ["VITE_", "TAURI_"],
  build: {
    // Windows 只跑 WebView2，直接用其支持的基线
    target: "chrome105",
    outDir: "dist",
    minify: "esbuild",
    sourcemap: false,
  },
});
