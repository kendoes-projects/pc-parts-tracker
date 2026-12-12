import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Built files go straight into dashboard/ so server.py serves them.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: { outDir: "../dashboard/dist", emptyOutDir: true },
});
