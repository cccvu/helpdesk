/** Embed URL prefixes the editor keeps by default: YouTube's player pages. */
export const YOUTUBE_EMBEDS = [
  "https://www.youtube.com/embed/",
  "https://www.youtube-nocookie.com/embed/",
];

// Percent-encoded "/", "\" or "." could be decoded by a server into a path
// outside the allowed prefix, so any of them rejects the URL.
const ENCODED_PATH_TRICK = /%(?:2f|5c|2e)/i;

/**
 * True when `src` is an absolute https URL under one of `prefixes` (same host,
 * default port, no credentials, path starting with the prefix's path).
 * @param {unknown} src
 * @param {readonly string[]} prefixes
 * @returns {boolean}
 */
export function isAllowedIframeSrc(src, prefixes) {
  if (typeof src !== "string" || !Array.isArray(prefixes)) return false;
  let url;
  try {
    url = new URL(src);
  } catch {
    return false;
  }
  if (url.protocol !== "https:" || url.port !== "") return false;
  if (url.username || url.password) return false;
  if (ENCODED_PATH_TRICK.test(url.pathname)) return false;
  return prefixes.some((prefix) => {
    let allowed;
    try {
      allowed = new URL(prefix);
    } catch {
      return false;
    }
    return (
      allowed.protocol === "https:" &&
      allowed.hostname === url.hostname &&
      allowed.port === url.port &&
      url.pathname.startsWith(allowed.pathname)
    );
  });
}

/**
 * Hostnames of `prefixes` for a host-level allowlist; a leading "www." is
 * dropped so dot-suffix matching still accepts the bare domain.
 * @param {readonly string[]} prefixes
 * @returns {string[]}
 */
export function allowlistHosts(prefixes) {
  const hosts = new Set();
  for (const prefix of prefixes) {
    try {
      hosts.add(new URL(prefix).hostname.replace(/^www\./, ""));
    } catch {
      // not a URL: contributes no host
    }
  }
  return [...hosts];
}
