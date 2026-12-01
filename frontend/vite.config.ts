/// <reference types="vitest/config" />
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// Both values come from the environment so a busy port is a config change,
// not a code edit: VITE_PORT=5174 VITE_API_TARGET=http://localhost:8010.
const apiProxy = {
  "/api": {
    target: process.env.VITE_API_TARGET ?? "http://localhost:8000",
    changeOrigin: true,
  },
};

/**
 * Precache the real build output.
 *
 * public/sw.js ships with no asset list because Vite's filenames are
 * content-hashed and only known after the bundle is written. This plugin
 * prepends the manifest and a build id at closeBundle time, so `sw.js` stays
 * plain, readable JavaScript with no Workbox dependency.
 */
function precacheServiceWorker(): Plugin {
  return {
    name: "pecunia-precache",
    apply: "build",
    closeBundle() {
      const dist = path.resolve(__dirname, "dist");
      const swPath = path.join(dist, "sw.js");
      if (!fs.existsSync(swPath)) return;

      const files: string[] = [];
      const walk = (dir: string) => {
        for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
          const full = path.join(dir, entry.name);
          if (entry.isDirectory()) walk(full);
          else files.push("/" + path.relative(dist, full).split(path.sep).join("/"));
        }
      };
      walk(dist);

      const precache = files.filter(
        (file) => !file.endsWith(".map") && file !== "/sw.js" && !file.startsWith("/screenshots/"),
      );
      const build = `${Date.now().toString(36)}-${precache.length}`;
      const header = [
        `self.__PECUNIA_BUILD__ = ${JSON.stringify(build)};`,
        `self.__PECUNIA_PRECACHE__ = ${JSON.stringify(precache)};`,
        "",
      ].join("\n");

      fs.writeFileSync(swPath, header + fs.readFileSync(swPath, "utf8"));
      console.log(`[pwa] precached ${precache.length} files as build ${build}`);
    },
  };
}

export default defineConfig({
  plugins: [react(), precacheServiceWorker()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          echarts: ["echarts/core", "echarts/charts", "echarts/components", "echarts/renderers"],
          vendor: ["react", "react-dom", "react-router-dom", "@tanstack/react-query"],
        },
      },
    },
  },
  // Both values come from the environment so a busy port is a config change,
  // not a code edit: VITE_PORT=5174 VITE_API_TARGET=http://localhost:8010.
  server: {
    port: Number(process.env.VITE_PORT ?? 5173),
    strictPort: false,
    proxy: apiProxy,
  },
  // `vite preview` is what `npm run verify:pwa` drives: production bundle,
  // production service worker, real proxied API.
  preview: {
    port: Number(process.env.VITE_PREVIEW_PORT ?? 4173),
    proxy: apiProxy,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    globals: true,
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
