/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin } from "vite";

/**
 * In the built page, a Content-Security-Policy <meta> that lets the page talk to this Supabase
 * project only. Vercel's header (vercel.json) allows any *.supabase.co; a browser applies both,
 * so the page ends up allowed to reach the one project and nothing else. Not used by the dev
 * server, whose hot reload needs inline scripts.
 */
function supabaseOnly(url: string): Plugin {
  return {
    name: "supabase-only-csp",
    apply: "build",
    transformIndexHtml(html) {
      const host = new URL(url).host;
      const policy = [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        `connect-src 'self' https://${host} wss://${host}`,
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
      ].join("; ");
      return html.replace(
        "<!-- csp -->",
        `<meta http-equiv="Content-Security-Policy" content="${policy}" />`,
      );
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "VITE_"); // the dashboard folder: npm runs scripts there
  const url = env.VITE_SUPABASE_URL || "https://example.supabase.co";
  return {
    plugins: [react(), supabaseOnly(url)],
    envPrefix: "VITE_",
    // About 500 kB is mostly supabase-js; one file is fine for a small dashboard.
    build: { sourcemap: false, modulePreload: { polyfill: false }, chunkSizeWarningLimit: 600 },
    server: { host: "127.0.0.1", port: 5173, strictPort: true },
    test: {
      environment: "jsdom",
      setupFiles: ["src/test/setup.ts"],
      env: {
        VITE_SUPABASE_URL: "https://abcdefghijklmnop.supabase.co",
        VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test",
      },
    },
  };
});
