import type { NextConfig } from "next";

// Build-time guard (review MVP-006a): the dev initData bypass must never
// leak into a production build — a production bundle carrying a ready-made
// initData string would let anyone open the app outside Telegram.
if (
  process.env.NODE_ENV === "production" &&
  process.env.NEXT_PUBLIC_DEV_INITDATA
) {
  throw new Error(
    "NEXT_PUBLIC_DEV_INITDATA must not be set in production builds"
  );
}

// Strict security headers (CSP + HSTS) are baked in for production builds
// only. The dev server (`next dev`) is intentionally left without CSP:
// Next.js dev tooling needs inline scripts and a websocket HMR connection,
// and the default NEXT_PUBLIC_API_BASE_URL there is plain http://localhost.
const isProductionBuild = process.env.NODE_ENV === "production";

const TELEGRAM_ORIGIN = "https://telegram.org";
const API_BASE_URL: string =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001";

function contentSecurityPolicy(): string {
  // connect-src: the API base URL is allowed only when served over HTTPS —
  // a prod build must never depend on a plain-http origin (mixed content),
  // so a non-https NEXT_PUBLIC_API_BASE_URL is simply not added.
  const apiOrigin = API_BASE_URL.startsWith("https://") ? ` ${API_BASE_URL}` : "";
  const directives = [
    "default-src 'self'",
    // The official Telegram WebApp SDK (telegram-web-app.js) is the only
    // external script this app loads.
    `script-src 'self' ${TELEGRAM_ORIGIN}`,
    // 'unsafe-inline' is required by Tailwind/shadcn runtime styles and the
    // styles Next.js injects.
    "style-src 'self' 'unsafe-inline'",
    `img-src 'self' data: ${TELEGRAM_ORIGIN}`,
    `connect-src 'self' ${TELEGRAM_ORIGIN}${apiOrigin}`,
    // X-Frame-Options is deliberately NOT set: Telegram Web clients embed
    // the Mini App in an iframe, which X-Frame-Options: DENY/SAMEORIGIN
    // would block. frame-ancestors is the CSP replacement and mirrors the
    // Telegram Web clients: https://web.telegram.org (Web A / Web K, both
    // served from that origin; the official docs do not publish a fixed
    // iframe-domain list), plus https://*.telegram.org as the superset for
    // other official *.telegram.org hosts (e.g. oauth.telegram.org).
    // Native mobile/desktop Telegram clients render a webview and are not
    // affected by frame-ancestors.
    "frame-ancestors https://web.telegram.org https://*.telegram.org",
  ];
  return directives.join("; ");
}

const nextConfig: NextConfig = {
  /* config options here */
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async headers() {
    if (!isProductionBuild) {
      return [];
    }
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: contentSecurityPolicy() },
          // Production only: HSTS with a 2-year max-age.
          {
            key: "Strict-Transport-Security",
            value: "max-age=63072000; includeSubDomains",
          },
        ],
      },
    ];
  },
};

export default nextConfig;
