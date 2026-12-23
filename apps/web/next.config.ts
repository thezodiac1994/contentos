import type { NextConfig } from "next";

const apiUpstream = (process.env.API_UPSTREAM_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

const nextConfig: NextConfig = {
  transpilePackages: ["@contentos/ui", "@contentos/contracts"],
  reactStrictMode: true,
  async rewrites() {
    return [
      {
        source: "/api/v1/:path*",
        destination: `${apiUpstream}/api/v1/:path*`,
      },
    ];
  },
};

export default nextConfig;
