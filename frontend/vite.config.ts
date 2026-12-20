import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

/**
 * Compiles the React + TypeScript + Tailwind v4 + shadcn/ui + TanStack Table +
 * Apache ECharts + PDF.js frontend directly into the frozen backend static targets:
 *   src/research_ui/research.js
 *   src/research_ui/research.css
 * Zero backend changes; 100% CSP default-src 'self' compliant.
 */
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "src"),
    },
  },
  define: {
    "process.env.NODE_ENV": JSON.stringify("production"),
  },
  build: {
    outDir: path.resolve(__dirname, "../src/research_ui"),
    emptyOutDir: false,
    cssCodeSplit: false,
    sourcemap: false,
    target: "es2022",
    rollupOptions: {
      input: path.resolve(__dirname, "src/main.tsx"),
      output: {
        format: "iife",
        name: "FiScoApp",
        inlineDynamicImports: true,
        entryFileNames: "research.js",
        assetFileNames: (assetInfo) => {
          if (assetInfo.name && assetInfo.name.endsWith(".css")) {
            return "research.css";
          }
          return "assets/[name][extname]";
        },
      },
    },
  },
});
