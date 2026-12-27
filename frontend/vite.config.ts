import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import {resolve} from "node:path";

// The frontend only talks to the Member 1 FastAPI backend.
export default defineConfig({
  plugins: [react()],
  build:{rollupOptions:{input:{main:resolve(__dirname,"index.html"),knowledge:resolve(__dirname,"knowledge.html"),conflicts:resolve(__dirname,"conflicts.html")}}},
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.VITE_API_TARGET ?? "http://localhost:8000",
        changeOrigin: true,
      },
      "/health": {
        target: process.env.VITE_API_TARGET ?? "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
