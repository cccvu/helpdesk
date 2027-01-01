/** Embed URL prefixes the editor keeps by default: YouTube's player pages. */
export const YOUTUBE_EMBEDS = [
  "https://www.youtube.com/embed/",
  "https://www.youtube-nocookie.com/embed/",
];

// Percent-encoded "/", "\" or "." could be decoded by a server into a path
// outside the allowed prefix, so any of them rejects the URL.
const ENCODED_PATH_TRICK = /%(?:2f|5c|2e)/i;

// Browsers resolve an iframe src against the page ("https:host/x" is a path on its
// origin, "//host/x" takes its scheme): only "https://" counts; the base is foreign.
const RELATIVE_BASE = "https://relative.invalid/";
const ABSOLUTE_HTTPS = /^https:\/\//i;
const ABSOLUTE_HTTP_OR_HTTPS = /^https?:\/\//i;

/**
 * True when `src` is an absolute https URL under one of `prefixes` (same host,
 * default port, no credentials, path starting with the prefix's path).
 * @param {unknown} src
 * @param {readonly string[]} prefixes
 * @returns {boolean}
 */
export function isAllowedIframeSrc(src, prefixes) {
  if (typeof src !== "string" || !Array.isArray(prefixes)) return false;
  if (!ABSOLUTE_HTTPS.test(src.trimStart())) return false;
  let url;
  try {
    url = new URL(src, RELATIVE_BASE);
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
 * `src` in the form `prefixes` allow: as is when allowed, else an http or a bare
 * or "m." host alias of an allowed "www." host rewritten to https and "www.".
 * Null when no such form is allowed.
 * @param {unknown} src
 * @param {readonly string[]} prefixes
 * @returns {string | null}
 */
export function canonicalIframeSrc(src, prefixes) {
  if (isAllowedIframeSrc(src, prefixes)) return /** @type {string} */ (src);
  if (typeof src !== "string" || !Array.isArray(prefixes)) return null;
  if (!ABSOLUTE_HTTP_OR_HTTPS.test(src.trimStart())) return null;
  let url;
  try {
    url = new URL(src, RELATIVE_BASE);
  } catch {
    return null;
  }
  url.protocol = "https:";
  const bare = url.hostname.replace(/^m\./, "");
  const www = `www.${bare}`;
  if (allowedHostnames(prefixes).has(www)) url.hostname = www;
  return isAllowedIframeSrc(url.href, prefixes) ? url.href : null;
}

function allowedHostnames(prefixes) {
  const hosts = new Set();
  for (const prefix of prefixes) {
    try {
      hosts.add(new URL(prefix).hostname);
    } catch {
      // not a URL: contributes no host
    }
  }
  return hosts;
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
