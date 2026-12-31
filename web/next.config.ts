import type { NextConfig } from "next";

import { addresses } from "./lib/addresses.mjs";

// In production the page is plain files, served by Nginx next to the API.
// In development, `next dev` passes /api on to the API, so the sign-in cookie works.
const config: NextConfig =
  process.env.NODE_ENV === "production"
    ? { output: "export" }
    : {
        // For a phone: this computer's own addresses (see phone.mjs) and VS Code's port forwarding.
        // Next.js blocks its scripts for every other address, and then no button works.
        allowedDevOrigins: [...addresses(), "**.devtunnels.ms"],
        // Compression would hold back the live updates.
        compress: false,
        rewrites: async () => [
          {
            source: "/api/:path*",
            destination: `${process.env.API_URL ?? "http://127.0.0.1:8000"}/api/:path*`,
          },
        ],
      };

export default config;
