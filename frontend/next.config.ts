import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Emit .next/standalone with a self-contained server.js and only the runtime
  // dependencies, so the production image does not ship node_modules.
  output: "standalone",

  // Compressed here rather than by Caddy, whose encoder holds back a page's
  // loading state until its slow data is ready. Next sends each part as soon as
  // it is ready, and Caddy leaves already compressed responses alone, so
  // nothing is compressed twice.
  compress: true,
};

export default nextConfig;
