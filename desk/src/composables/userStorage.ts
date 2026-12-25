import { cookieUser } from "../userCacheGate.js";
import { useStorage } from "@vueuse/core";

/** localStorage keyed per signed-in user, so one never reads another's; the
 * values stay after sign-out. Reads the session cookie, not the auth store:
 * this runs at module load, before pinia exists. */
export function userStorage<T>(key: string, fallback: T) {
  return useStorage<T>(userKey(key), fallback);
}

export function userKey(key: string): string {
  return `${key}:${cookieUser(document.cookie) || "guest"}`;
}
