/**
 * Reload-once handling of stale lazy chunks. Run with:
 *   node --test src/chunkReload.test.mjs
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  RELOAD_GUARD_MS,
  RELOAD_KEY,
  isChunkLoadError,
  reloadOnce,
} from "./chunkReload.js";

function fakeStorage(entries = {}) {
  const map = new Map(Object.entries(entries));
  return {
    map,
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
  };
}

function counter() {
  const fn = () => {
    fn.calls += 1;
  };
  fn.calls = 0;
  return fn;
}

describe("isChunkLoadError", () => {
  test("Chromium's failed dynamic import", () => {
    const err = new TypeError(
      "Failed to fetch dynamically imported module: https://example.com/assets/Agents-1a2b3c.js"
    );
    assert.equal(isChunkLoadError(err), true);
  });

  test("Firefox's failed dynamic import", () => {
    const err = new TypeError(
      "error loading dynamically imported module: https://example.com/assets/Sla-1a2b3c.js"
    );
    assert.equal(isChunkLoadError(err), true);
  });

  test("Safari's failed module script", () => {
    const err = new TypeError("Importing a module script failed.");
    assert.equal(isChunkLoadError(err), true);
  });

  test("Vite's failed CSS preload", () => {
    const err = new Error("Unable to preload CSS for /assets/Teams-1a2b3c.css");
    assert.equal(isChunkLoadError(err), true);
  });

  test("an error named ChunkLoadError", () => {
    const err = new Error("Loading chunk 7 failed.");
    err.name = "ChunkLoadError";
    assert.equal(isChunkLoadError(err), true);
  });

  test("a bare message string", () => {
    assert.equal(
      isChunkLoadError("Failed to fetch dynamically imported module: /a.js"),
      true
    );
  });

  test("other errors are not chunk errors", () => {
    for (const err of [
      new TypeError("Cannot read properties of undefined (reading 'name')"),
      new Error("Failed to fetch"),
      new SyntaxError("Unexpected token '<'"),
      "Failed to fetch",
      { message: 42 },
      {},
      null,
      undefined,
    ]) {
      assert.equal(isChunkLoadError(err), false, String(err?.message ?? err));
    }
  });
});

describe("reloadOnce", () => {
  test("reloads and records the time when nothing was recorded", () => {
    const storage = fakeStorage();
    const reload = counter();
    assert.equal(reloadOnce(storage, 1_000_000, reload), true);
    assert.equal(reload.calls, 1);
    assert.equal(storage.map.get(RELOAD_KEY), "1000000");
  });

  test("does not reload again within the guard window", () => {
    const storage = fakeStorage({ [RELOAD_KEY]: "1000000" });
    const reload = counter();
    const now = 1_000_000 + RELOAD_GUARD_MS - 1;
    assert.equal(reloadOnce(storage, now, reload), false);
    assert.equal(reload.calls, 0);
    assert.equal(storage.map.get(RELOAD_KEY), "1000000");
  });

  test("reloads again once the guard window has passed", () => {
    const storage = fakeStorage({ [RELOAD_KEY]: "1000000" });
    const reload = counter();
    const now = 1_000_000 + RELOAD_GUARD_MS;
    assert.equal(reloadOnce(storage, now, reload), true);
    assert.equal(reload.calls, 1);
    assert.equal(storage.map.get(RELOAD_KEY), String(now));
  });

  test("a second call right after a reload is refused", () => {
    const storage = fakeStorage();
    const reload = counter();
    assert.equal(reloadOnce(storage, 5_000_000, reload), true);
    assert.equal(reloadOnce(storage, 5_000_001, reload), false);
    assert.equal(reload.calls, 1);
  });

  test("a garbage timestamp does not block the reload", () => {
    const storage = fakeStorage({ [RELOAD_KEY]: "not-a-number" });
    const reload = counter();
    assert.equal(reloadOnce(storage, 1_000_000, reload), true);
    assert.equal(reload.calls, 1);
  });

  test("a timestamp in the future (the clock went back) does not block", () => {
    const storage = fakeStorage({ [RELOAD_KEY]: "2000000" });
    const reload = counter();
    assert.equal(reloadOnce(storage, 1_990_000, reload), true);
    assert.equal(reload.calls, 1);
    assert.equal(storage.map.get(RELOAD_KEY), "1990000");
  });

  test("does not reload without storage", () => {
    const reload = counter();
    assert.equal(reloadOnce(null, 1_000_000, reload), false);
    assert.equal(reload.calls, 0);
  });

  test("does not reload when storage cannot be read", () => {
    const reload = counter();
    const storage = {
      getItem() {
        throw new Error("SecurityError");
      },
      setItem() {},
    };
    assert.equal(reloadOnce(storage, 1_000_000, reload), false);
    assert.equal(reload.calls, 0);
  });

  test("does not reload when storage cannot be written", () => {
    const reload = counter();
    const storage = {
      getItem: () => null,
      setItem() {
        throw new Error("QuotaExceededError");
      },
    };
    assert.equal(reloadOnce(storage, 1_000_000, reload), false);
    assert.equal(reload.calls, 0);
  });
});
