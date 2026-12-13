/**
 * Plain ESM with no imports, so `node --test` runs its tests with no build
 * step: node --test src/components/newRowsTracker.test.mjs
 */

/**
 * Counts rows that arrived since the list last loaded (the "N new" pill) and
 * coalesces the reloads they cause. Call `event()` per new-row notice and
 * `reconnect()` after a socket reconnect (notices may be lost). Wrap every
 * reload in `startReload()` (false: one is in flight, and it is queued) and
 * `reloadSucceeded()` / `reloadFailed()`; true from those means notices came
 * during the reload, so run (or offer) exactly one more. `count` is the
 * notices not yet shown, or null when unknown. A success keeps only notices
 * that arrived after its start; a failure keeps everything (issue 173).
 * Any other list load (a filter, Reload) shows the new rows too: call
 * `startLoad()` as it starts, and the function it returns once it succeeds.
 * @returns {{
 *   readonly count: number | null,
 *   readonly reloading: boolean,
 *   event(): void,
 *   reconnect(): void,
 *   startReload(): boolean,
 *   reloadSucceeded(): boolean,
 *   reloadFailed(): boolean,
 *   startLoad(): () => void,
 * }}
 */
export function newRowsTracker() {
  let count = 0;
  let unknown = false;
  let inFlight = false;
  // Since the in-flight reload started: its result may lack these.
  let countSince = 0;
  let unknownSince = false;
  let again = false;
  // Monotonic, so a load knows what arrived after it started.
  let events = 0;
  let reconnects = 0;

  return {
    get count() {
      return unknown ? null : count;
    },
    get reloading() {
      return inFlight;
    },
    event() {
      events += 1;
      count += 1;
      if (inFlight) {
        countSince += 1;
        again = true;
      }
    },
    reconnect() {
      reconnects += 1;
      unknown = true;
      if (inFlight) {
        unknownSince = true;
        again = true;
      }
    },
    startReload() {
      if (inFlight) {
        again = true;
        return false;
      }
      inFlight = true;
      countSince = 0;
      unknownSince = false;
      again = false;
      return true;
    },
    reloadSucceeded() {
      if (!inFlight) return false;
      inFlight = false;
      count = countSince;
      unknown = unknownSince;
      const more = again;
      again = false;
      return more;
    },
    reloadFailed() {
      if (!inFlight) return false;
      inFlight = false;
      const more = again;
      again = false;
      return more;
    },
    startLoad() {
      const eventsAtStart = events;
      const reconnectsAtStart = reconnects;
      return () => {
        const after = events - eventsAtStart;
        count = Math.min(count, after);
        countSince = Math.min(countSince, after);
        if (reconnects === reconnectsAtStart) {
          unknown = false;
          unknownSince = false;
        }
      };
    },
  };
}
