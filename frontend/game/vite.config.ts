import { defineConfig } from "vite";

export default defineConfig({
  base: "/miniapp-assets/",
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:5001",
      "/card-images": "http://127.0.0.1:5001",
    },
  },
});
