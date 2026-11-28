import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Local dev: /api -> FastAPI. In AWS, CloudFront routes /api/* to the backend Function URL.
export default defineConfig({
  plugins: [react()],
  define: { global: "globalThis" }, // amazon-cognito-identity-js expects Node's `global`
  optimizeDeps: { esbuildOptions: { define: { global: "globalThis" } } },
  server: { port: 5180, proxy: { "/api": { target: process.env.BACKEND_URL ?? "http://127.0.0.1:8010", changeOrigin: true } } },
});
