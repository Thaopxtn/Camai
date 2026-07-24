import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    const apiTarget = process.env.CAMAI_DEV_API_URL;
    const go2rtcTarget = process.env.CAMAI_DEV_GO2RTC_URL;
    const rules: Array<{source: string; destination: string}> = [];
    if (apiTarget) rules.push({source: "/api/:path*", destination: `${apiTarget}/api/:path*`});
    if (go2rtcTarget) rules.push({source: "/go2rtc/:path*", destination: `${go2rtcTarget}/go2rtc/:path*`});
    return rules;
  },
};

export default nextConfig;
