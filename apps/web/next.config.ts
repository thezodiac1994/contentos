import type { NextConfig } from "next";

const onVercel = process.env.VERCEL === "1";
const hostedApi = onVercel && process.env.API_UPSTREAM_URL?.startsWith("https://");
// The rewrite below is written into the build, so a missing address cannot be fixed afterwards.
// Previews without one still build, on demo data.
if (process.env.VERCEL_ENV === "production" && !hostedApi) {
  throw new Error("Set API_UPSTREAM_URL to the https:// address of the ContentOS API, then redeploy");
}
const apiUpstream = (process.env.API_UPSTREAM_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

const nextConfig: NextConfig = {
  transpilePackages: ["@contentos/ui", "@contentos/contracts"],
  reactStrictMode: true,
  // A hosted build with an API shows live data unless told otherwise; local builds stay on demo data.
  ...(hostedApi && { env: { NEXT_PUBLIC_DATA_MODE: process.env.NEXT_PUBLIC_DATA_MODE ?? "live" } }),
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
