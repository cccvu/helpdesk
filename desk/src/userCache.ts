/** Stands in for `idb-keyval` (vite.config.js redirects the bare import here),
 * so frappe-ui's cached resources are never read or written for another user. */
import * as idb from "idb-keyval/dist/index.js";
import type { UseStore } from "idb-keyval/dist/index.js";
import {
  CACHE_DB,
  CACHE_STORE,
  createClosingStore,
  createUserCacheGate,
} from "./userCacheGate.js";

function browserStorage(): Storage | undefined {
  try {
    return window.localStorage;
  } catch {
    return undefined;
  }
}

const idbFactory = typeof indexedDB === "undefined" ? undefined : indexedDB;
const store: UseStore | undefined =
  idbFactory && createClosingStore(idbFactory, CACHE_DB, CACHE_STORE);

const gate = createUserCacheGate({
  indexedDB: idbFactory,
  localStorage: browserStorage(),
  readCookie: () => document.cookie,
  clearStore: () => idb.clear(store),
  setTimeout: (fn: () => void, ms: number) => window.setTimeout(fn, ms),
  clearTimeout: (id?: number) => window.clearTimeout(id),
});

export const ready: Promise<boolean> = gate.ready;
export const clearUserCache: () => Promise<void> = gate.clearUserCache;

type Key = IDBValidKey;
const run = gate.run as <T>(op: () => Promise<T>, fallback?: T) => Promise<T>;

export const get = <T = any>(key: Key, s = store) =>
  run(() => idb.get<T>(key, s));
export const getMany = <T = any>(keys: Key[], s = store) =>
  run(
    () => idb.getMany<T>(keys, s),
    keys.map(() => undefined as T)
  );
export const keys = <K extends Key = Key>(s = store) =>
  run(() => idb.keys<K>(s), []);
export const values = <T = any>(s = store) => run(() => idb.values<T>(s), []);
export const entries = <K extends Key = Key, V = any>(s = store) =>
  run(() => idb.entries<K, V>(s), []);
export const set = (key: Key, value: any, s = store) =>
  run(() => idb.set(key, value, s));
export const setMany = (items: [Key, any][], s = store) =>
  run(() => idb.setMany(items, s));
export const update = <T = any>(
  key: Key,
  updater: (old: T | undefined) => T,
  s = store
) => run(() => idb.update<T>(key, updater, s));
export const del = (key: Key, s = store) => run(() => idb.del(key, s));
export const delMany = (keyList: Key[], s = store) =>
  run(() => idb.delMany(keyList, s));
export const clear = (s = store) => run(() => idb.clear(s));
export const { createStore, promisifyRequest } = idb;
export type { UseStore };
