import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// On a laptop: `npm run dev` serves the page on :5173 and forwards /api to the FastAPI backend on :8000,
// the same way Azure Static Web Apps forwards /api to App Service. So the code never needs a backend URL.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": { target: process.env.API_URL ?? "http://localhost:8000", changeOrigin: true } },
  },
});
