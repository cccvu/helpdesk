/**
 * Truth tables for newRowsTracker.js. Run with:
 *   node --test src/components/newRowsTracker.test.mjs
 * The parent repo's heavy tests run it with the production image's Node.
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { newRowsTracker } from "./newRowsTracker.js";

describe("newRowsTracker", () => {
  test("starts empty and idle", () => {
    const t = newRowsTracker();
    assert.equal(t.count, 0);
    assert.equal(t.reloading, false);
  });

  test("events count while idle; a reload clears them", () => {
    const t = newRowsTracker();
    t.event();
    t.event();
    assert.equal(t.count, 2);
    assert.equal(t.startReload(), true);
    assert.equal(t.reloading, true);
    assert.equal(t.count, 2, "the pill keeps its count while loading");
    assert.equal(t.reloadSucceeded(), false);
    assert.equal(t.count, 0);
    assert.equal(t.reloading, false);
  });

  test("an event during an in-flight reload survives its success", () => {
    const t = newRowsTracker();
    t.event();
    t.startReload();
    t.event();
    assert.equal(t.count, 2);
    assert.equal(t.reloadSucceeded(), true, "one more reload is wanted");
    assert.equal(t.count, 1);
  });

  test("a failed reload keeps the count, events during it included", () => {
    const t = newRowsTracker();
    t.event();
    t.event();
    t.event();
    t.startReload();
    assert.equal(t.reloadFailed(), false);
    assert.equal(t.count, 3);
    assert.equal(t.reloading, false);

    t.startReload();
    t.event();
    assert.equal(t.reloadFailed(), true);
    assert.equal(t.count, 4);
  });

  test("a burst during a reload coalesces into exactly one follow-up", () => {
    const t = newRowsTracker();
    t.event();
    assert.equal(t.startReload(), true);
    for (let i = 0; i < 10; i++) {
      t.event();
      assert.equal(t.startReload(), false, "no second request in flight");
    }
    assert.equal(t.count, 11);
    assert.equal(t.reloadSucceeded(), true);
    assert.equal(t.count, 10);
    // The one follow-up.
    assert.equal(t.startReload(), true);
    assert.equal(t.reloadSucceeded(), false, "nothing more after it");
    assert.equal(t.count, 0);
  });

  test("a reload asked for while one is in flight runs once after it", () => {
    const t = newRowsTracker();
    t.startReload();
    assert.equal(t.startReload(), false);
    assert.equal(t.startReload(), false);
    assert.equal(t.reloadSucceeded(), true);
    assert.equal(t.startReload(), true);
    assert.equal(t.reloadSucceeded(), false);
  });

  test("the count is unknown after a reconnect, until a reload succeeds", () => {
    const t = newRowsTracker();
    t.event();
    t.reconnect();
    assert.equal(t.count, null);
    t.event();
    assert.equal(t.count, null);
    t.startReload();
    assert.equal(t.reloadFailed(), false);
    assert.equal(t.count, null, "a failure keeps it unknown");
    t.startReload();
    assert.equal(t.reloadSucceeded(), false);
    assert.equal(t.count, 0);
  });

  test("a reconnect during a reload stays unknown after its success", () => {
    const t = newRowsTracker();
    t.startReload();
    t.reconnect();
    assert.equal(t.count, null);
    assert.equal(t.reloadSucceeded(), true);
    assert.equal(t.count, null);
  });

  test("a reconnect before a reload starts is cleared by its success", () => {
    const t = newRowsTracker();
    t.reconnect();
    t.startReload();
    t.event();
    assert.equal(t.reloadSucceeded(), true);
    assert.equal(t.count, 1);
  });

  test("a settle with no reload in flight is a no-op", () => {
    const t = newRowsTracker();
    t.event();
    assert.equal(t.reloadSucceeded(), false);
    assert.equal(t.reloadFailed(), false);
    assert.equal(t.count, 1);
  });

  test("the user's own load clears the count; an event during it survives", () => {
    const t = newRowsTracker();
    t.event();
    t.event();
    const loaded = t.startLoad();
    t.event();
    loaded();
    assert.equal(t.count, 1);
  });

  test("a failed load (never settled) keeps the count", () => {
    const t = newRowsTracker();
    t.event();
    t.startLoad();
    assert.equal(t.count, 1);
  });

  test("a load clears an unknown count, unless a reconnect came during it", () => {
    const t = newRowsTracker();
    t.reconnect();
    t.startLoad()();
    assert.equal(t.count, 0);
    const loaded = t.startLoad();
    t.reconnect();
    loaded();
    assert.equal(t.count, null);
  });

  test("a load during a reload caps what that reload keeps", () => {
    const t = newRowsTracker();
    t.startReload();
    t.event();
    const loaded = t.startLoad();
    loaded();
    assert.equal(t.count, 0);
    assert.equal(t.reloadSucceeded(), true, "the event still asks for one more");
    assert.equal(t.count, 0, "the load already showed that event");
  });

  test("a load during a reload clears that reload's reconnect", () => {
    const t = newRowsTracker();
    t.startReload();
    t.reconnect();
    const loaded = t.startLoad();
    loaded();
    assert.equal(t.count, 0, "the load showed every row");
    assert.equal(t.reloadSucceeded(), true, "the reconnect asks for one more");
    assert.equal(t.count, 0, "known, not unknown, after the reload");
  });

  test("trackers are independent", () => {
    const a = newRowsTracker();
    const b = newRowsTracker();
    a.event();
    assert.equal(a.count, 1);
    assert.equal(b.count, 0);
  });
});
