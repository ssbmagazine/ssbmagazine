import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Base path: "/ssbmagazine/" for GitHub Pages (default). The Cloudflare
// Worker build serves the site from the domain root and sets VITE_BASE=/
// (worker/scripts/build-site.mjs).
function basePath(value: string | undefined) {
  const base = value?.trim();
  if (!base) return "/ssbmagazine/";
  return `/${base.replace(/^\/+|\/+$/g, "")}/`.replace(/^\/\/$/, "/");
}

export default defineConfig({
  base: basePath(process.env.VITE_BASE),
  plugins: [react()],
});
