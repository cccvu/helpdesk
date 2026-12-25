/**
 * The per-user cache gate, with fake IndexedDB, localStorage and timers. Run with:
 *   node --test src/userCacheGate.test.mjs
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  CACHE_DB,
  LEGACY_DB,
  MARKER,
  RETRY_DELAYS_MS,
  SEARCH_PREFIX,
  UNSCOPED_DRAFT,
  cookieUser,
  createClosingStore,
  createUserCacheGate,
} from "./userCacheGate.js";

const settle = () => new Promise((resolve) => setImmediate(resolve));

function fakeStorage(entries = {}) {
  const map = new Map(Object.entries(entries));
  return {
    map,
    get length() {
      return map.size;
    },
    key: (i) => [...map.keys()][i] ?? null,
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
  };
}

/** deleteDatabase returns a request the test resolves by hand. `requests`
 * holds the cache database's; `names` every database a delete was asked for. */
function fakeIndexedDB() {
  const requests = [];
  const names = [];
  return {
    requests,
    names,
    deleteDatabase(name) {
      const req = { name };
      names.push(name);
      if (name !== LEGACY_DB) requests.push(req);
      return req;
    },
  };
}

function fakeTimers() {
  const pending = new Map();
  let next = 1;
  return {
    pending,
    setTimeout(fn, ms) {
      pending.set(next, { fn, ms });
      return next++;
    },
    clearTimeout(id) {
      pending.delete(id);
    },
    /** Fire the earliest timer with this delay. */
    fire(ms) {
      for (const [id, t] of pending) {
        if (t.ms === ms) {
          pending.delete(id);
          t.fn();
          return true;
        }
      }
      return false;
    },
  };
}

function setup({ cookie = "user_id=b%40example.com", storage = {}, idb } = {}) {
  const env = {
    cookie,
    localStorage: fakeStorage(storage),
    indexedDB: idb === undefined ? fakeIndexedDB() : idb,
    timers: fakeTimers(),
    calls: [],
    cleared: 0,
  };
  env.gate = createUserCacheGate({
    indexedDB: env.indexedDB,
    localStorage: env.localStorage,
    readCookie: () => env.cookie,
    clearStore: async () => {
      env.cleared++;
    },
    setTimeout: env.timers.setTimeout,
    clearTimeout: env.timers.clearTimeout,
  });
  return env;
}

describe("ready", () => {
  test("the same user as the marker keeps the cache without deleting", async () => {
    const env = setup({ storage: { [MARKER]: "b@example.com" } });
    assert.equal(await env.gate.ready, true);
    assert.equal(env.indexedDB.requests.length, 0);
  });

  test("a new user deletes the cache, then sets the marker and drops saved searches", async () => {
    const env = setup({
      storage: {
        [MARKER]: "a@example.com",
        "helpdesk_search:open": "{}",
        theme: "dark",
      },
    });
    const [req] = env.indexedDB.requests;
    assert.equal(req.name, CACHE_DB);
    assert.notEqual(CACHE_DB, LEGACY_DB);
    req.onsuccess();
    assert.equal(await env.gate.ready, true);
    assert.equal(env.localStorage.getItem(MARKER), "b@example.com");
    assert.equal(env.localStorage.getItem("helpdesk_search:open"), null);
    assert.equal(env.localStorage.getItem("theme"), "dark");
  });

  test("a failed delete disables the cache and keeps the marker unset", async () => {
    const env = setup();
    env.indexedDB.requests[0].onerror();
    assert.equal(await env.gate.ready, false);
    assert.equal(env.localStorage.getItem(MARKER), null);
    assert.equal(env.timers.pending.size, 0);
  });

  test("a throwing deleteDatabase disables the cache", async () => {
    const env = setup({
      idb: {
        deleteDatabase() {
          throw new Error("SecurityError");
        },
      },
    });
    assert.equal(await env.gate.ready, false);
  });

  test("a blocked delete fails closed and a retry later sets the marker", async () => {
    const env = setup();
    env.indexedDB.requests[0].onblocked();
    assert.equal(await env.gate.ready, false);
    assert.ok(env.timers.fire(RETRY_DELAYS_MS[0]), "a retry is scheduled");
    assert.equal(env.indexedDB.requests.length, 2);
    env.indexedDB.requests[1].onsuccess();
    await settle();
    assert.equal(env.localStorage.getItem(MARKER), "b@example.com");
    assert.equal(await env.gate.ready, false, "this page stays uncached");
    assert.equal(env.timers.pending.size, 0, "no further retries");
  });

  test("a delete with no answer times out, fails closed and retries", async () => {
    const env = setup();
    assert.ok(env.timers.fire(3000));
    assert.equal(await env.gate.ready, false);
    assert.ok(env.timers.fire(RETRY_DELAYS_MS[0]));
    assert.equal(env.indexedDB.requests.length, 2);
  });

  test("retries back off and stop after the last delay", async () => {
    const env = setup();
    env.indexedDB.requests[0].onblocked();
    await env.gate.ready;
    for (const delay of RETRY_DELAYS_MS) {
      assert.ok(env.timers.fire(delay), `retry after ${delay} ms`);
      env.indexedDB.requests.at(-1).onblocked();
      await settle();
    }
    assert.equal(env.indexedDB.requests.length, RETRY_DELAYS_MS.length + 1);
    assert.equal(env.timers.pending.size, 0);
  });

  test("a late success of the first request sets the marker and skips the retry", async () => {
    const env = setup();
    const [req] = env.indexedDB.requests;
    req.onblocked();
    await env.gate.ready;
    req.onsuccess();
    env.timers.fire(RETRY_DELAYS_MS[0]);
    assert.equal(env.localStorage.getItem(MARKER), "b@example.com");
    assert.equal(env.indexedDB.requests.length, 1);
  });

  test("Guest, no session or no IndexedDB disables the cache", async () => {
    for (const env of [
      setup({ cookie: "user_id=Guest" }),
      setup({ cookie: "" }),
      setup({ idb: null }),
    ]) {
      assert.equal(await env.gate.ready, false);
      assert.equal(env.indexedDB?.requests?.length ?? 0, 0);
    }
  });
});

describe("saved searches and the legacy database", () => {
  const search = `${SEARCH_PREFIX}open`;

  test("a marked boot keeps saved searches and leaves the legacy database", async () => {
    const env = setup({
      storage: { [MARKER]: "b@example.com", [search]: "{}" },
    });
    assert.equal(await env.gate.ready, true);
    assert.equal(env.localStorage.getItem(search), "{}");
    assert.deepEqual(env.indexedDB.names, []);
  });

  test("an unmarked boot also asks to delete the legacy database", () => {
    const env = setup({ storage: { [MARKER]: "a@example.com" } });
    assert.deepEqual(env.indexedDB.names.sort(), [CACHE_DB, LEGACY_DB].sort());
  });

  test("a throwing legacy delete still deletes the cache database", async () => {
    const requests = [];
    const env = setup({
      idb: {
        deleteDatabase(name) {
          if (name === LEGACY_DB) throw new Error("SecurityError");
          const req = { name };
          requests.push(req);
          return req;
        },
      },
    });
    requests[0].onsuccess();
    assert.equal(await env.gate.ready, true);
  });

  test("a blocked delete still drops saved searches", async () => {
    const env = setup({
      storage: { [MARKER]: "a@example.com", [search]: "{}" },
    });
    env.indexedDB.requests[0].onblocked();
    assert.equal(await env.gate.ready, false);
    assert.equal(env.localStorage.getItem(search), null);
  });

  test("a failed delete still drops saved searches", async () => {
    const env = setup({
      storage: { [MARKER]: "a@example.com", [search]: "{}" },
    });
    env.indexedDB.requests[0].onerror();
    assert.equal(await env.gate.ready, false);
    assert.equal(env.localStorage.getItem(search), null);
  });

  test("no IndexedDB or no session with a stale marker drops saved searches", () => {
    for (const opts of [{ idb: null }, { cookie: "" }]) {
      const env = setup({
        ...opts,
        storage: { [MARKER]: "a@example.com", [search]: "{}" },
      });
      assert.equal(env.localStorage.getItem(search), null);
    }
  });

  test("searches saved after an unmarked boot survive its late delete", async () => {
    const env = setup({ storage: { [MARKER]: "a@example.com" } });
    const [req] = env.indexedDB.requests;
    req.onblocked();
    await env.gate.ready;
    env.localStorage.setItem(search, "{}");
    req.onsuccess();
    assert.equal(env.localStorage.getItem(MARKER), "b@example.com");
    assert.equal(env.localStorage.getItem(search), "{}");
  });

  test("a retry asks to delete the legacy database again", async () => {
    const env = setup();
    env.indexedDB.requests[0].onblocked();
    await env.gate.ready;
    env.timers.fire(RETRY_DELAYS_MS[0]);
    assert.equal(env.indexedDB.names.filter((n) => n === LEGACY_DB).length, 2);
  });

  test("a retry that finds another user in the cookie deletes nothing", async () => {
    const env = setup();
    env.indexedDB.requests[0].onblocked();
    await env.gate.ready;
    const asked = env.indexedDB.names.length;
    env.cookie = "user_id=c%40example.com";
    assert.ok(env.timers.fire(RETRY_DELAYS_MS[0]));
    assert.equal(env.indexedDB.names.length, asked);
    assert.equal(env.localStorage.getItem(MARKER), null);
  });
});

describe("run", () => {
  async function readyGate() {
    const env = setup({ storage: { [MARKER]: "b@example.com" } });
    await env.gate.ready;
    return env;
  }

  test("runs operations for the boot user", async () => {
    const env = await readyGate();
    assert.equal(await env.gate.run(async () => "cached"), "cached");
  });

  test("a cookie changed mid-session makes reads undefined and writes no-ops", async () => {
    const env = await readyGate();
    env.cookie = "user_id=c%40example.com";
    let wrote = false;
    assert.equal(await env.gate.run(async () => "a's data"), undefined);
    await env.gate.run(async () => {
      wrote = true;
    });
    assert.equal(wrote, false);
    assert.deepEqual(await env.gate.run(async () => ["k"], []), []);
  });

  test("a failing operation resolves to the fallback instead of rejecting", async () => {
    const env = await readyGate();
    assert.deepEqual(
      await env.gate.run(() => Promise.reject(new Error("quota")), []),
      []
    );
    assert.equal(
      await env.gate.run(() => {
        throw new Error("InvalidStateError");
      }),
      undefined
    );
  });

  test("nothing runs while the gate is closed", async () => {
    const env = setup();
    env.indexedDB.requests[0].onblocked();
    let ran = false;
    await env.gate.run(async () => {
      ran = true;
    });
    assert.equal(ran, false);
  });
});

describe("clearUserCache", () => {
  test("removes the marker and clears the store when the cache was in use", async () => {
    const env = setup({ storage: { [MARKER]: "b@example.com" } });
    await env.gate.clearUserCache();
    assert.equal(env.localStorage.getItem(MARKER), null);
    assert.equal(env.cleared, 1);
  });

  test("drops saved searches whether or not the store is in use", async () => {
    for (const env of [
      setup({ storage: { [MARKER]: "b@example.com" } }),
      setup({ idb: null, storage: { [MARKER]: "b@example.com" } }),
    ]) {
      env.localStorage.setItem(`${SEARCH_PREFIX}open`, "{}");
      env.localStorage.setItem("theme", "dark");
      await env.gate.clearUserCache();
      assert.equal(env.localStorage.getItem(`${SEARCH_PREFIX}open`), null);
      assert.equal(env.localStorage.getItem("theme"), "dark");
    }
  });

  test("never throws or clears when ready is false", async () => {
    const env = setup();
    env.indexedDB.requests[0].onerror();
    env.localStorage.removeItem = () => {
      throw new Error("SecurityError");
    };
    await env.gate.clearUserCache();
    assert.equal(env.cleared, 0);
  });

  test("gives up after its time limit when clearing hangs", async () => {
    const timers = fakeTimers();
    const gate = createUserCacheGate({
      indexedDB: fakeIndexedDB(),
      localStorage: fakeStorage({ [MARKER]: "b@example.com" }),
      readCookie: () => "user_id=b%40example.com",
      clearStore: () => new Promise(() => {}),
      setTimeout: timers.setTimeout,
      clearTimeout: timers.clearTimeout,
    });
    const done = gate.clearUserCache();
    assert.ok(timers.fire(2000));
    await done;
  });
});

describe("legacy drafts", () => {
  const legacy = [
    "emailBoxContent42",
    "quotedEmailBoxContent42",
    "commentBoxContent42",
    "emailBoxContent",
    "bulk-reply",
    "bulk-attachments",
  ];
  const kept = [
    "emailBoxContent42:b@example.com",
    "quotedEmailBoxContent42:b@example.com",
    "commentBoxContent42:guest",
    "bulk-reply:b@example.com",
    "bulk-attachments:b@example.com",
    "bulk-reply-old",
    "appearance_theme",
    "hd_return_path",
    "from-email",
  ];

  test("the pattern matches unscoped drafts only", () => {
    for (const key of legacy) assert.ok(UNSCOPED_DRAFT.test(key), key);
    for (const key of kept) assert.ok(!UNSCOPED_DRAFT.test(key), key);
  });

  test("every boot removes the unscoped drafts, even without a session", () => {
    const storage = Object.fromEntries(
      [...legacy, ...kept].map((key) => [key, "x"])
    );
    const env = setup({ cookie: "", storage });
    assert.deepEqual([...env.localStorage.map.keys()], kept);
  });
});

describe("helpers", () => {
  test("cookieUser decodes the user and treats Guest as no user", () => {
    assert.equal(cookieUser("sid=1; user_id=b%40example.com"), "b@example.com");
    assert.equal(cookieUser("user_id=Guest"), "");
    assert.equal(cookieUser(""), "");
  });

  test("the closing store closes its connection on versionchange and reopens", async () => {
    let opens = 0;
    const dbs = [];
    const idb = {
      open() {
        opens++;
        const db = {
          closed: false,
          close() {
            this.closed = true;
          },
          transaction: () => ({ objectStore: () => "store" }),
        };
        dbs.push(db);
        const req = { result: db };
        setImmediate(() => req.onsuccess());
        return req;
      },
    };
    const store = createClosingStore(idb, CACHE_DB, "keyval");
    assert.equal(await store("readonly", (s) => s), "store");
    dbs[0].onversionchange();
    assert.equal(dbs[0].closed, true);
    await store("readonly", (s) => s);
    assert.equal(opens, 2);
  });
});
