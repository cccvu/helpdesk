/** Decides whether frappe-ui's IndexedDB cache may be used by the signed-in
 * user. Browser objects are injected so the logic runs under `node --test`. */

// Builds without the gate (an older release mid-deploy or after a rollback)
// write idb-keyval's default database without the marker: never read it.
export const CACHE_DB = "helpdesk-cache";
export const LEGACY_DB = "keyval-store";
export const CACHE_STORE = "keyval";
export const MARKER = "hd_cache_user";
export const SEARCH_PREFIX = "helpdesk_search:";
export const UNSCOPED_DRAFT =
  /^(?:(?:quotedE|e)mailBoxContent|commentBoxContent)[^:]*$|^bulk-(?:reply|attachments)$/;
export const RETRY_DELAYS_MS = [5000, 15000, 60000, 300000];

/** The `user_id` cookie's user; "" for Guest or no session. */
export function cookieUser(cookie) {
  const params = new URLSearchParams(
    String(cookie || "")
      .split("; ")
      .join("&")
  );
  const user = params.get("user_id") || "";
  return user === "Guest" ? "" : user;
}

function removeKeys(storage, matches) {
  try {
    const found = [];
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (key !== null && matches(key)) found.push(key);
    }
    found.forEach((key) => storage.removeItem(key));
  } catch {
    // Storage disabled or throwing: nothing to clean.
  }
}

/** An idb-keyval store whose connection closes on `versionchange`, so it
 * never blocks another tab's deleteDatabase; it reopens on the next call. */
export function createClosingStore(indexedDB, dbName, storeName) {
  let dbp;
  const open = () => {
    if (dbp) return dbp;
    const mine = new Promise((resolve, reject) => {
      const req = indexedDB.open(dbName);
      req.onupgradeneeded = () => req.result.createObjectStore(storeName);
      req.onsuccess = () => {
        const db = req.result;
        db.onversionchange = db.onclose = () => {
          if (dbp === mine) dbp = undefined;
          db.close();
        };
        resolve(db);
      };
      req.onerror = () => reject(req.error);
    });
    dbp = mine;
    mine.catch(() => {
      if (dbp === mine) dbp = undefined;
    });
    return mine;
  };
  return (mode, callback) =>
    open().then((db) =>
      callback(db.transaction(storeName, mode).objectStore(storeName))
    );
}

export function createUserCacheGate({
  indexedDB,
  localStorage,
  readCookie,
  clearStore,
  setTimeout,
  clearTimeout,
  deleteTimeoutMs = 3000,
  clearTimeoutMs = 2000,
  retryDelaysMs = RETRY_DELAYS_MS,
}) {
  const currentUser = () => {
    try {
      return cookieUser(readCookie());
    } catch {
      return "";
    }
  };
  const bootUser = currentUser();
  const sameUser = () => bootUser !== "" && currentUser() === bootUser;
  const marked = () => {
    try {
      return localStorage.getItem(MARKER) === bootUser;
    } catch {
      return false;
    }
  };

  const isSearch = (key) => key.startsWith(SEARCH_PREFIX);
  if (localStorage) {
    removeKeys(localStorage, (key) => UNSCOPED_DRAFT.test(key));
    if (!marked()) removeKeys(localStorage, isSearch);
  }

  function onDeleted() {
    try {
      localStorage.setItem(MARKER, bootUser);
    } catch {
      // The next load deletes again.
    }
  }

  // "ok", "error" or "pending" (blocked or slow). A pending request that
  // succeeds later still sets the marker, but this page's `ready` stays false.
  function attemptDelete() {
    try {
      indexedDB.deleteDatabase(LEGACY_DB);
    } catch {
      // Best effort: this build never reads it.
    }
    return new Promise((resolve) => {
      let timer;
      const settle = (result) => {
        clearTimeout(timer);
        resolve(result);
      };
      try {
        const req = indexedDB.deleteDatabase(CACHE_DB);
        req.onsuccess = () => {
          onDeleted();
          settle("ok");
        };
        req.onerror = () => settle("error");
        req.onblocked = () => settle("pending");
        timer = setTimeout(() => settle("pending"), deleteTimeoutMs);
      } catch {
        settle("error");
      }
    });
  }

  function retry(attempt) {
    if (attempt >= retryDelaysMs.length) return;
    setTimeout(() => {
      if (!sameUser() || marked()) return;
      attemptDelete().then((result) => {
        if (result === "pending") retry(attempt + 1);
      });
    }, retryDelaysMs[attempt]);
  }

  let ready;
  if (!bootUser || !indexedDB || !localStorage) {
    ready = Promise.resolve(false);
  } else if (marked()) {
    ready = Promise.resolve(true);
  } else {
    ready = attemptDelete().then((result) => {
      if (result === "pending") retry(0);
      return result === "ok";
    });
  }

  /** Runs a cache operation only for the user this page booted as. */
  function run(op, fallback) {
    return ready
      .then((ok) => (ok && sameUser() ? op() : fallback))
      .then(
        (value) => value,
        () => fallback
      );
  }

  /** For sign-out: never rejects, settles within `clearTimeoutMs`. */
  function clearUserCache() {
    try {
      localStorage?.removeItem(MARKER);
    } catch {
      // Best effort: the clear() below still empties the store.
    }
    if (localStorage) removeKeys(localStorage, isSearch);
    return new Promise((resolve) => {
      const timer = setTimeout(resolve, clearTimeoutMs);
      ready
        .then((ok) => (ok ? clearStore() : undefined))
        .catch(() => undefined)
        .then(() => {
          clearTimeout(timer);
          resolve();
        });
    });
  }

  return { bootUser, ready, run, clearUserCache };
}
