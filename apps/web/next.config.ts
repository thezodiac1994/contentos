import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  transpilePackages: ["@contentos/ui", "@contentos/contracts"],
  reactStrictMode: true,
};

export default nextConfig;
