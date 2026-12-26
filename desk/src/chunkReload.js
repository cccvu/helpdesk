// After a deploy, an open tab still points at the previous build's chunk
// names, which no longer exist; one full reload fetches the new index.

export const RELOAD_KEY = "helpdesk:chunk-reload-at";
export const RELOAD_GUARD_MS = 60 * 1000;

const CHUNK_ERROR_MESSAGES = [
  "Failed to fetch dynamically imported module", // Chromium
  "error loading dynamically imported module", // Firefox
  "Importing a module script failed", // Safari
  "Unable to preload CSS", // Vite's CSS preload helper
];

export function isChunkLoadError(err) {
  if (!err) return false;
  if (err.name === "ChunkLoadError") return true;
  const message = typeof err === "string" ? err : err.message;
  if (typeof message !== "string") return false;
  return CHUNK_ERROR_MESSAGES.some((text) => message.includes(text));
}

/**
 * Reloads unless a reload already happened in the last minute, so a chunk
 * that is really missing can't loop the page. If storage is unavailable the
 * guard can't be kept, so it doesn't reload. Returns whether it reloaded.
 */
export function reloadOnce(storage, now, reload) {
  try {
    const last = Number(storage.getItem(RELOAD_KEY));
    if (last && now - last >= 0 && now - last < RELOAD_GUARD_MS) return false;
    storage.setItem(RELOAD_KEY, String(now));
  } catch {
    return false;
  }
  reload();
  return true;
}
