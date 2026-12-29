/**
 * Motivation vs Logic
 * Motivation: Pages were compiled with http://127.0.0.1:8080, so a deployed
 * portal kept showing the developer machine.
 * Logic: Loopback keeps that local API. Any other host uses the page origin,
 * which on staging is CloudFront HTTPS.
 */

const LOCAL_API = "http://127.0.0.1:8080";

export const STAGING_CLOUDFRONT_DOMAIN = "d13b140h08qjom.cloudfront.net";
export const STAGING_HTTPS_MCP_URL = `https://${STAGING_CLOUDFRONT_DOMAIN}/mcp`;

export function localHost(hostname: string): boolean {
  const host = hostname.trim().toLowerCase();
  return host === "localhost" || host === "127.0.0.1" || host === "[::1]" || host === "::1";
}

export function apiBase(location: { hostname: string; origin: string } | null): string {
  if (!location || localHost(location.hostname) || !location.origin) return LOCAL_API;
  return location.origin;
}

export function apiMcpUrl(location: { hostname: string; origin: string } | null): string {
  return `${apiBase(location)}/mcp`;
}

export function httpsMcpUrl(location?: { hostname: string; origin: string } | null, fallback?: string): string {
  if (fallback && fallback.startsWith("https://")) return fallback;
  if (location && location.origin.startsWith("https://")) return `${location.origin}/mcp`;
  return STAGING_HTTPS_MCP_URL;
}

export function httpMcpUrl(location?: { hostname: string; origin: string } | null, fallback?: string): string {
  if (fallback && fallback.startsWith("http://") && !fallback.startsWith("https://")) return fallback;
  // Bugs vs Fixes
  // Bug: A missing location falls through to the staging load balancer, so the
  // first paint of a local MCP or API page labels that host as the local default.
  // Fix: Treat a missing location as loopback, matching apiBase(null).
  if (!location || localHost(location.hostname)) return `${LOCAL_API}/mcp`;
  if (location.origin.startsWith("http://") && !location.origin.startsWith("https://")) {
    return `${location.origin}/mcp`;
  }
  // Bugs vs Fixes
  // Bug: An HTTPS staging page fell through to the retired load balancer HTTP URL.
  // Fix: Keep the HTTPS page origin, matching httpsMcpUrl.
  if (location.origin.startsWith("https://")) return `${location.origin}/mcp`;
  return STAGING_HTTPS_MCP_URL;
}
