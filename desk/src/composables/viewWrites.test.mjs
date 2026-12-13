/**
 * Failure cases of the view-write queue, with injected fake timers. Run with:
 *   node --test src/composables/viewWrites.test.mjs
 * The parent repo's heavy tests run it with the production image's Node.
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  createViewWrites,
  defaultViewName,
  ViewForgotten,
} from "./viewWrites.js";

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
function setup({ insert, update, findExisting } = {}) {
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
    findExisting: (view) => {
      calls.push(["find", view]);
      return findExisting ? findExisting(view) : Promise.resolve(undefined);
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
      ["insert", "find", "insert"]
    );
    assert.deepEqual(calls[2][1], { filters: 2 });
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
    assert.deepEqual(
      calls.map((c) => c[0]),
      ["insert", "find", "insert", "find"],
      "one insert and its one retry"
    );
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

  test("a write that falls due during a failed insert rides the retry", async () => {
    const first = deferred();
    let n = 0;
    const { queue, calls, fire } = setup({
      insert: () => (++n === 1 ? first.promise : Promise.resolve("HD-5")),
    });
    const a = queue.write("k", { filters: 1, sort: "x" });
    await fire(); // insert 1 in flight
    const b = queue.write("k", { filters: 2 });
    await fire(); // b falls due while the insert is in flight
    first.reject(new Error("boom"));
    assert.deepEqual(await Promise.all([a, b]), ["HD-5", "HD-5"]);
    assert.deepEqual(
      calls.map((c) => c[0]),
      ["insert", "find", "insert"],
      "no trailing update"
    );
    assert.deepEqual(calls[2][1], { filters: 2, sort: "x" }, "newest wins");
  });

  test("a refused insert whose view exists updates that view instead", async () => {
    let inserts = 0;
    const { queue, calls, fire } = setup({
      insert: () => {
        inserts++;
        return Promise.reject(new Error("Only one default view is allowed"));
      },
      findExisting: () => Promise.resolve("HD-3"),
    });
    const first = queue.write("k", { filters: 1 });
    await fire();
    assert.equal(await first, "HD-3");
    assert.deepEqual(calls, [
      ["insert", { filters: 1 }],
      ["find", { filters: 1 }],
      ["update", "HD-3", { filters: 1 }],
    ]);
    await Promise.all([queue.write("k", { filters: 2 }), fire()]);
    assert.deepEqual(calls[3], ["update", "HD-3", { filters: 2 }]);
    assert.equal(inserts, 1, "never inserts again");
  });

  test("a refused insert with no existing view still fails", async () => {
    const { queue, calls, fire } = setup({
      insert: () => Promise.reject(new Error("refused")),
      findExisting: () => Promise.resolve(undefined),
    });
    const outcome = queue.write("k", { filters: 1 }).then(
      () => "resolved",
      (e) => e.message
    );
    await fire();
    assert.equal(await outcome, "refused");
    assert.ok(!calls.some((c) => c[0] === "update"));
  });

  test("forget drops a queued write to the deleted view: it never inserts", async () => {
    const { queue, calls, fire, timers } = setup();
    const pending = queue.write("A", { filters: 1 }, "A");
    const outcome = pending.then(
      () => "resolved",
      (e) => e
    );
    queue.forget("A");
    assert.equal(timers.size, 0, "its timer is cleared");
    await fire();
    assert.ok((await outcome) instanceof ViewForgotten);
    assert.deepEqual(calls, []);
  });

  test("forget during an update in flight drops the write queued behind it", async () => {
    const update = deferred();
    const { queue, calls, fire } = setup({ update: () => update.promise });
    const first = queue.write("A", { filters: 1 }, "A");
    await fire();
    const queued = queue
      .write("A", { filters: 2 }, "A")
      .then(() => "resolved", (e) => e instanceof ViewForgotten);
    await fire(); // due behind the update
    queue.forget("A");
    update.resolve();
    await first;
    assert.equal(await queued, true);
    await fire();
    assert.deepEqual(calls, [["update", "A", { filters: 1 }]]);
  });

  test("forget during the update of a found view stops the retry insert", async () => {
    const update = deferred();
    const { queue, calls, fire } = setup({
      insert: () => Promise.reject(new Error("refused")),
      findExisting: () => Promise.resolve("HD-3"),
      update: () => update.promise,
    });
    const outcome = queue.write("k", { filters: 1 }).then(
      () => "resolved",
      (e) => e instanceof ViewForgotten
    );
    await fire();
    queue.forget("HD-3");
    update.reject(new Error("gone"));
    assert.equal(await outcome, true, "cancelled, not failed");
    assert.deepEqual(
      calls.map((c) => c[0]),
      ["insert", "find", "update"]
    );
  });

  test("forget during an insert in flight skips the lookup when the insert fails", async () => {
    const insert = deferred();
    const { queue, calls, fire } = setup({
      insert: () => insert.promise,
      findExisting: () => Promise.resolve("HD-3"),
    });
    const outcome = queue.write("k", { filters: 1 }).then(
      () => "resolved",
      (e) => e instanceof ViewForgotten
    );
    await fire();
    queue.forget("k");
    insert.reject(new Error("refused"));
    assert.equal(await outcome, true);
    await fire();
    assert.deepEqual(
      calls.map((c) => c[0]),
      ["insert"],
      "no lookup, no retry"
    );
  });

  test("an update in flight to a view deleted meanwhile rejects as forgotten", async () => {
    const update = deferred();
    const { queue, calls, fire } = setup({ update: () => update.promise });
    const outcome = queue.write("A", { filters: 1 }, "A").then(
      () => "resolved",
      (e) => e instanceof ViewForgotten
    );
    await fire();
    queue.forget("A");
    update.reject(new Error("not found"));
    assert.equal(await outcome, true, "no generic failure");
    assert.deepEqual(calls, [["update", "A", { filters: 1 }]]);
  });

  test("a found view whose update fails is retried as an update, not an insert", async () => {
    let updates = 0;
    const { queue, calls, fire } = setup({
      insert: () => Promise.reject(new Error("Only one default view")),
      findExisting: () => Promise.resolve("HD-3"),
      update: () =>
        ++updates === 1 ? Promise.reject(new Error("boom")) : Promise.resolve(),
    });
    const first = queue.write("k", { filters: 1 });
    await fire();
    assert.equal(await first, "HD-3");
    assert.deepEqual(calls, [
      ["insert", { filters: 1 }],
      ["find", { filters: 1 }],
      ["update", "HD-3", { filters: 1 }],
      ["update", "HD-3", { filters: 1 }],
    ]);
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

describe("defaultViewName", () => {
  const views = [
    { name: "other-dt", is_default: 1, user: "u", dt: "HD Agent" },
    { name: "other-user", is_default: 1, user: "x", dt: "HD Ticket" },
    { name: "not-default", is_default: 0, user: "u", dt: "HD Ticket" },
    { name: "mine", is_default: 1, user: "u", dt: "HD Ticket" },
  ];

  test("finds the user's default view of the doctype", () => {
    assert.equal(defaultViewName(views, "u", "HD Ticket"), "mine");
  });

  test("ignores another doctype, another user and non-default views", () => {
    assert.equal(
      defaultViewName(views.slice(0, 3), "u", "HD Ticket"),
      undefined
    );
    assert.equal(defaultViewName(views, "u", "HD Agent"), "other-dt");
    assert.equal(defaultViewName(views, "x", "HD Agent"), undefined);
    assert.equal(defaultViewName(views, "y", "HD Ticket"), undefined);
  });

  test("an empty or missing list has none", () => {
    assert.equal(defaultViewName([], "u", "HD Ticket"), undefined);
    assert.equal(defaultViewName(undefined, "u", "HD Ticket"), undefined);
  });
});
