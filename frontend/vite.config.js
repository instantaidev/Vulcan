import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // Forward /api calls to the FastAPI backend
    proxy: { "/api": process.env.VITE_API_TARGET || "http://localhost:8000" },
  },
  // Component tests opt in to jsdom with a "// @vitest-environment jsdom" comment; the others stay in node.
  test: { setupFiles: ["./src/test/setup.js"] },
});
