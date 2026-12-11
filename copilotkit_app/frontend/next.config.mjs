import path from "node:path";
import { fileURLToPath } from "node:url";

// Pin the project root to this folder. An empty package-lock.json at the repo
// root otherwise makes Next.js infer the repo root and fail to resolve
// node_modules (e.g. "Cannot find module '@copilotkit/react-ui/styles.css'").
const root = path.dirname(fileURLToPath(import.meta.url));

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Hide the floating "N" dev badge; it sat over the landing page's corner.
  devIndicators: false,
  turbopack: { root },
  outputFileTracingRoot: root,
  experimental: {
    // Turbopack's on-disk dev cache grew past 3 GB here, then served stale
    // modules ("Cannot find module …styles.css") and pushed the dev server
    // to ~5–6 GB of memory until it hung and the page kept reloading.
    turbopackFileSystemCacheForDev: false,
  },
};

export default nextConfig;
