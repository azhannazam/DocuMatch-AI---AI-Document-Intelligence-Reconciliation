import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { loadEnv, type CommonServerOptions } from "vite";
import { defineConfig } from "vitest/config";

const repoRoot = fileURLToPath(new URL("..", import.meta.url));

const securityHeaders = {
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "no-referrer",
};
// Only for the production build: the dev server needs inline scripts for hot reload.
const contentSecurityPolicy =
  "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";

export default defineConfig(({ mode }) => {
  // Real environment variables win over the repository's .env. Only these three names are read,
  // and nothing here reaches the browser bundle.
  const env = loadEnv(mode, repoRoot, ["HOST", "BACKEND_PORT", "FRONTEND_PORT"]);

  const server: CommonServerOptions = {
    host: env.HOST || "127.0.0.1",
    port: Number(env.FRONTEND_PORT || 3000),
    strictPort: true,
    headers: securityHeaders,
    proxy: {
      "/api": {
        target: `http://127.0.0.1:${env.BACKEND_PORT || 8000}`,
        // Adds X-Forwarded-For, so the backend can tell a phone from this computer.
        xfwd: true,
        configure: (proxy) => {
          proxy.on("error", (_error, _request, response) => {
            if ("headersSent" in response && !response.headersSent) {
              response.writeHead(502, { "Content-Type": "text/plain" });
              response.end("The backend is not reachable.");
            } else {
              response.destroy();
            }
          });
          // If the backend stops in the middle of an answer, the browser has to notice. Otherwise
          // the live connection stays open for ever and never reconnects.
          proxy.on("proxyRes", (answer, _request, response) => {
            answer.on("close", () => {
              if (!answer.complete) response.destroy();
            });
          });
        },
      },
    },
  };

  return {
    plugins: [react(), tailwindcss()],
    server,
    preview: {
      ...server,
      headers: { ...securityHeaders, "Content-Security-Policy": contentSecurityPolicy },
    },
    // One bundle is fine here: it comes from this computer or the local network.
    build: { chunkSizeWarningLimit: 800 },
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      restoreMocks: true,
      unstubGlobals: true,
      // Tests that type whole forms key by key take several seconds on a busy CI machine.
      testTimeout: 15_000,
    },
  };
});
