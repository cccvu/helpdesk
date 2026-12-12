/**
 * Failure cases of the view-write queue, with injected fake timers. Run with:
 *   node --test src/composables/viewWrites.test.mjs
 * The parent repo's heavy tests run it with the production image's Node.
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { createViewWrites } from "./viewWrites.js";

const settle = () => new Promise((resolve) => setImmediate(resolve));

function deferred() {
  const d = {};
  d.promise = new Promise((resolve, reject) => {
    d.resolve = resolve;
    d.reject = reject;
  });
  return d;
}

// A fake clock: `fire()` runs every pending timer, whatever its delay.
function setup({ insert, update } = {}) {
  const timers = new Map();
  let next = 1;
  const calls = [];
  const queue = createViewWrites({
    insert: (view) => {
      calls.push(["insert", view]);
      return insert ? insert(view, calls) : Promise.resolve("HD-1");
    },
    update: (name, view) => {
      calls.push(["update", name, view]);
      return update ? update(name, view) : Promise.resolve();
    },
    setTimer: (fn) => {
      timers.set(next, fn);
      return next++;
    },
    clearTimer: (id) => timers.delete(id),
  });
  const fire = async () => {
    const fns = [...timers.values()];
    timers.clear();
    fns.forEach((fn) => fn());
    await settle();
  };
  return { queue, calls, fire, timers };
}

describe("view writes", () => {
  test("two views written within the window are both persisted", async () => {
    const { queue, calls, fire } = setup();
    const a = queue.write("A", { filters: "a" }, "A");
    const b = queue.write("B", { filters: "b" }, "B");
    await fire();
    assert.deepEqual(calls, [
      ["update", "A", { filters: "a" }],
      ["update", "B", { filters: "b" }],
    ]);
    assert.deepEqual(await Promise.all([a, b]), ["A", "B"]);
  });

  test("a burst on one view sends one update with the last state", async () => {
    const { queue, calls, fire, timers } = setup();
    const writes = [1, 2, 3].map((n) => queue.write("A", { filters: n }, "A"));
    assert.equal(timers.size, 1, "each write restarts the one timer");
    await fire();
    assert.deepEqual(calls, [["update", "A", { filters: 3 }]]);
    await Promise.all(writes);
  });

  test("an insert that rejects once is retried once and every waiter lands", async () => {
    let attempts = 0;
    const { queue, calls, fire } = setup({
      insert: () =>
        ++attempts === 1
          ? Promise.reject(new Error("boom"))
          : Promise.resolve("HD-9"),
    });
    const first = queue.write("u:HD Ticket", { filters: 1 });
    const second = queue.write("u:HD Ticket", { filters: 2 });
    await fire();
    assert.deepEqual(await Promise.all([first, second]), ["HD-9", "HD-9"]);
    assert.deepEqual(
      calls.map((c) => c[0]),
      ["insert", "insert"]
    );
    assert.deepEqual(calls[1][1], { filters: 2 });
  });

  test("an insert that rejects twice surfaces the failure and makes no further calls", async () => {
    const { queue, calls, fire } = setup({
      insert: () => Promise.reject(new Error("boom")),
    });
    const first = queue.write("u:HD Ticket", { filters: 1 });
    const second = queue.write("u:HD Ticket", { filters: 2 });
    const outcomes = Promise.allSettled([first, second]);
    await fire();
    const results = await outcomes;
    assert.deepEqual(
      results.map((r) => r.status),
      ["rejected", "rejected"]
    );
    await fire();
    assert.equal(calls.length, 2, "one insert and its one retry");
  });

  test("writes during the insert send one update with the newest state", async () => {
    const insert = deferred();
    const { queue, calls, fire } = setup({ insert: () => insert.promise });
    const first = queue.write("u:HD Ticket", { filters: 1 });
    await fire();
    const during = [2, 3].map((n) => queue.write("u:HD Ticket", { filters: n }));
    await fire();
    assert.deepEqual(calls, [["insert", { filters: 1 }]], "waits for the insert");
    insert.resolve("HD-7");
    await Promise.all([first, ...during]);
    assert.deepEqual(calls, [
      ["insert", { filters: 1 }],
      ["update", "HD-7", { filters: 3 }],
    ]);
  });

  test("a later write updates the inserted view and never inserts again", async () => {
    const { queue, calls, fire } = setup();
    await Promise.all([queue.write("k", { n: 1 }), fire()]);
    await Promise.all([queue.write("k", { n: 2 }), fire()]);
    assert.deepEqual(calls, [
      ["insert", { n: 1 }],
      ["update", "HD-1", { n: 2 }],
    ]);
    queue.forget("HD-1");
    await Promise.all([queue.write("k", { n: 3 }), fire()]);
    assert.equal(calls[2][0], "insert", "a deleted view is inserted again");
  });

  test("partial writes to one view within the window are merged", async () => {
    const { queue, calls, fire } = setup();
    const pin = queue.write("A", { name: "A", pinned: 1 }, "A");
    const rename = queue.write("A", { name: "A", label: "x" }, "A");
    await fire();
    assert.deepEqual(calls, [
      ["update", "A", { name: "A", pinned: 1, label: "x" }],
    ]);
    await Promise.all([pin, rename]);
  });

  test("a callback chained on the write runs only after the write resolves", async () => {
    const update = deferred();
    const { queue, fire } = setup({ update: () => update.promise });
    let saved = 0;
    const done = queue.write("A", { filters: 1 }, "A").then(() => saved++);
    await fire();
    assert.equal(saved, 0, "the update is still in flight");
    update.resolve();
    await done;
    assert.equal(saved, 1);

    const failing = setup({ update: () => Promise.reject(new Error("boom")) });
    let failedSaved = 0;
    const failed = failing.queue
      .write("A", { filters: 1 }, "A")
      .then(() => failedSaved++, () => "rejected");
    await failing.fire();
    assert.equal(await failed, "rejected");
    assert.equal(failedSaved, 0, "never runs for a failed write");
  });
});
