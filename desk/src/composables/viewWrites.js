/**
 * Ordering of saved-view writes: per-view debounce, one insert per view that
 * has none yet, and every caller told how its write ended.
 *
 * Plain ESM with no imports, so `node --test` runs its tests with no build
 * step: node --test src/composables/viewWrites.test.mjs
 */

/** Rejects the writes `forget` dropped: they were cancelled, not failed. */
export class ViewForgotten extends Error {}

/** The name of `user`'s default view of doctype `dt`; HD View allows one (issue 184). */
export function defaultViewName(views, user, dt) {
  return (views || []).find(
    (v) => v.is_default && v.user === user && v.dt === dt
  )?.name;
}

/**
 * @param {object} deps
 * @param {(view: object) => Promise<string>} deps.insert creates the view, resolves with its name
 * @param {(name: string, view: object) => Promise<unknown>} deps.update
 * @param {(view: object) => Promise<string | undefined>} [deps.findExisting]
 *   after a refused insert: the name of the view that insert would have made, if one exists
 * @param {number} [deps.delay] debounce window in ms
 * @param {Function} [deps.setTimer]
 * @param {Function} [deps.clearTimer]
 */
export function createViewWrites({
  insert,
  update,
  findExisting = async () => undefined,
  delay = 300,
  setTimer = setTimeout,
  clearTimer = clearTimeout,
}) {
  const states = new Map();

  function stateOf(key) {
    if (!states.has(key)) {
      states.set(key, {
        name: undefined,
        view: undefined,
        waiters: [],
        timer: null,
        due: false,
        busy: false,
        forgotten: false,
      });
    }
    return states.get(key);
  }

  // One operation per key at a time: writes that fall due while an insert or
  // update is in flight wait for it, then go out as one write of the newest
  // state, so a second default-view insert can never start (issue 184).
  function pump(s) {
    if (s.busy || !s.due) return;
    s.due = false;
    s.busy = true;
    const view = s.view;
    s.view = undefined;
    run(s, view, s.waiters.splice(0));
  }

  // An insert whose response was lost may have committed: then the view
  // exists and gets an update, rather than a refused second insert (issue 184).
  async function insertOrFind(s, view) {
    try {
      s.name = await insert(view);
    } catch (e) {
      const name = s.forgotten
        ? undefined
        : await findExisting(view).catch(() => undefined);
      if (!name) throw e;
      s.name = name;
      await update(name, view);
    }
  }

  async function run(s, view, waiters) {
    try {
      if (s.name) {
        await update(s.name, view);
      } else {
        try {
          await insertOrFind(s, view);
        } catch (e) {
          if (s.forgotten) throw e;
          // the one retry, coalesced: it carries the newest state and every waiter
          if (s.due) {
            s.due = false;
            view = { ...view, ...s.view };
            s.view = undefined;
            waiters.push(...s.waiters.splice(0));
          }
          // a found view whose update failed is retried as an update (issue 184)
          if (s.name) await update(s.name, view);
          else await insertOrFind(s, view);
        }
      }
      waiters.forEach((w) => w.resolve(s.name));
    } catch (e) {
      // deleted mid-write: a cancellation, not a failure to report (issue 184)
      const err = s.forgotten
        ? new ViewForgotten(`view ${s.name} was deleted`)
        : e;
      waiters.forEach((w) => w.reject(err));
    } finally {
      s.busy = false;
      pump(s);
    }
  }

  /**
   * Queues `view` for the view `key`, which is `name` when it exists. Later
   * writes within the window are merged in, so a partial write (pin, rename)
   * never drops another. Resolves with the view's name once the write lands.
   */
  function write(key, view, name) {
    const s = stateOf(key);
    if (name) s.name = name;
    s.view = { ...s.view, ...view };
    if (s.timer != null) clearTimer(s.timer);
    s.timer = setTimer(() => {
      s.timer = null;
      s.due = true;
      pump(s);
    }, delay);
    return new Promise((resolve, reject) =>
      s.waiters.push({ resolve, reject })
    );
  }

  /**
   * The view called `name` was deleted: its queued writes are dropped (their
   * callers get ViewForgotten), and a later write starts afresh.
   */
  function forget(name) {
    states.forEach((s, key) => {
      if (key !== name && s.name !== name) return;
      if (s.timer != null) clearTimer(s.timer);
      s.timer = null;
      s.due = false;
      s.view = undefined;
      s.forgotten = true;
      const err = new ViewForgotten(`view ${name} was deleted`);
      s.waiters.splice(0).forEach((w) => w.reject(err));
      states.delete(key);
    });
  }

  return { write, forget };
}
