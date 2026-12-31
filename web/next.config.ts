import type { NextConfig } from "next";

// In production the page is plain files, served by Nginx next to the API.
// In development, `next dev` passes /api on to the API, so the sign-in cookie works.
const config: NextConfig =
  process.env.NODE_ENV === "production"
    ? { output: "export" }
    : {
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
