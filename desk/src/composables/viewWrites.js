/**
 * Ordering of saved-view writes: per-view debounce, one insert per view that
 * has none yet, and every caller told how its write ended.
 *
 * Plain ESM with no imports, so `node --test` runs its tests with no build
 * step: node --test src/composables/viewWrites.test.mjs
 */

/**
 * @param {object} deps
 * @param {(view: object) => Promise<string>} deps.insert creates the view, resolves with its name
 * @param {(name: string, view: object) => Promise<unknown>} deps.update
 * @param {number} [deps.delay] debounce window in ms
 * @param {Function} [deps.setTimer]
 * @param {Function} [deps.clearTimer]
 */
export function createViewWrites({
  insert,
  update,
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

  async function run(s, view, waiters) {
    try {
      if (s.name) {
        await update(s.name, view);
      } else {
        try {
          s.name = await insert(view);
        } catch (e) {
          // the one retry, coalesced: it carries the newest state and every waiter
          if (s.due) {
            s.due = false;
            view = { ...view, ...s.view };
            s.view = undefined;
            waiters.push(...s.waiters.splice(0));
          }
          s.name = await insert(view);
        }
      }
      waiters.forEach((w) => w.resolve(s.name));
    } catch (e) {
      waiters.forEach((w) => w.reject(e));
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

  /** The view called `name` was deleted: a later write must insert again. */
  function forget(name) {
    states.forEach((s) => {
      if (s.name === name) s.name = undefined;
    });
  }

  return { write, forget };
}
