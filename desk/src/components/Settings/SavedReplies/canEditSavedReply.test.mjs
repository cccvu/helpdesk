import assert from "node:assert/strict";
import { test } from "node:test";

import { canEditSavedReply } from "./canEditSavedReply.js";

const agent = { userId: "agent@example.com", isAdmin: false, isManager: false };

test("a new reply (no owner yet) is editable", () => {
  assert.equal(canEditSavedReply(undefined, agent), true);
  assert.equal(canEditSavedReply("", agent), true);
});

test("the owner edits their reply, whatever the case of the address", () => {
  assert.equal(canEditSavedReply("Agent@Example.com", agent), true);
});

test("another agent can't edit a shared reply", () => {
  assert.equal(canEditSavedReply("other@example.com", agent), false);
});

test("managers and admins edit any reply", () => {
  assert.equal(
    canEditSavedReply("other@example.com", { ...agent, isManager: true }),
    true
  );
  assert.equal(
    canEditSavedReply("other@example.com", { ...agent, isAdmin: true }),
    true
  );
});

test("no signed-in user id never matches an owner", () => {
  assert.equal(
    canEditSavedReply("other@example.com", {
      isAdmin: false,
      isManager: false,
    }),
    false
  );
});
