/**
 * Truth tables for assignee.js. Run with:
 *   node --test src/components/view-controls/filter/assignee.test.mjs
 * The parent repo's heavy tests run it with the production image's Node.
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  AT_ME_ASSIGNEE,
  assigneeDisplayValue,
  assigneeFilter,
  exactAssigneeValue,
  likeContainsValue,
  resolveAtMe,
} from "./assignee.js";

// The email goes in as is: the list API matches it exactly (helpdesk/api/doc.py).
const EMAILS = [
  "a@x.org",
  "e5_a@x.org",
  "100%@x",
  "back\\slash@x",
  "_%\\",
  'a"b@x',
  "",
];

describe("assigneeFilter and likeContainsValue", () => {
  test("a quoted, unescaped LIKE on _assign", () => {
    assert.deepEqual(assigneeFilter("a@x.org"), [
      "_assign",
      "like",
      '%"a@x.org"%',
    ]);
    assert.deepEqual(assigneeFilter("e5_a@x.org"), [
      "_assign",
      "like",
      '%"e5_a@x.org"%',
    ]);
  });

  for (const email of EMAILS) {
    test(`round trip ${JSON.stringify(email)}`, () => {
      assert.equal(likeContainsValue(assigneeFilter(email)[2]), email);
    });
  }

  const NOT_PATTERNS = [
    "%a@x%",
    "a@x",
    '"a@x"',
    '%"a@x"',
    '"a@x"%',
    '%""',
    '%"%',
    "",
    null,
    undefined,
    42,
    ['%"a"%'],
  ];
  for (const p of NOT_PATTERNS) {
    test(`likeContainsValue ${JSON.stringify(p)} → null`, () => {
      assert.equal(likeContainsValue(p), null);
    });
  }

  test("backslashes are shown as typed", () => {
    assert.equal(likeContainsValue('%"a\\_b"%'), "a\\_b");
  });
});

describe("exactAssigneeValue: the popover's condition", () => {
  test("a typed assignee with like or not like is one exact assignee", () => {
    for (const op of ["like", "not like"]) {
      assert.equal(
        exactAssigneeValue("_assign", op, "e5_a@x.org"),
        '%"e5_a@x.org"%'
      );
    }
  });

  test("@me stays for the server to resolve", () => {
    assert.equal(exactAssigneeValue("_assign", "like", "@me"), AT_ME_ASSIGNEE);
  });

  const NOT_APPLIED = [
    ["owner", "like", "a@x.org"],
    ["_assign", "equals", "a@x.org"],
    ["_assign", "in", "a@x.org"],
    ["_assign", "like", "%a@x%"],
    ["_assign", "like", '%"a@x"%'],
    ["_assign", "like", ["a@x.org"]],
    ["_assign", "like", null],
  ];
  for (const [field, op, value] of NOT_APPLIED) {
    test(`${field} ${op} ${JSON.stringify(value)} → null`, () => {
      assert.equal(exactAssigneeValue(field, op, value), null);
    });
  }
});

describe("assigneeDisplayValue: the chip's text", () => {
  test("an exact assignee shows as the plain email", () => {
    assert.equal(
      assigneeDisplayValue("_assign", '%"e5_a@x.org"%'),
      "e5_a@x.org"
    );
    assert.equal(assigneeDisplayValue("_assign", AT_ME_ASSIGNEE), "@me");
  });

  test("anything else is left to the caller", () => {
    assert.equal(assigneeDisplayValue("owner", '%"a@x.org"%'), null);
    assert.equal(assigneeDisplayValue("_assign", "%a@x%"), null);
    assert.equal(assigneeDisplayValue("_assign", ["a@x"]), null);
  });

  test("it reverses the popover's condition", () => {
    for (const email of EMAILS.filter((e) => !e.includes("%"))) {
      const value = exactAssigneeValue("_assign", "like", email);
      assert.equal(assigneeDisplayValue("_assign", value), email);
    }
  });
});

describe("resolveAtMe: the export's @me rule", () => {
  const ME = "e5_a@x.org";
  const EXACT = '%"e5_a@x.org"%';

  test("on _assign both forms are one exact assignee", () => {
    assert.equal(resolveAtMe("_assign", AT_ME_ASSIGNEE, ME), EXACT);
    assert.equal(resolveAtMe("_assign", "%@me%", ME), EXACT);
  });

  test("elsewhere the legacy form stays a loose match", () => {
    assert.equal(resolveAtMe("owner", "%@me%", ME), `%${ME}%`);
    assert.equal(resolveAtMe("owner", AT_ME_ASSIGNEE, ME), EXACT);
  });

  test("@me is the user on any field", () => {
    assert.equal(resolveAtMe("owner", "@me", ME), ME);
    assert.equal(resolveAtMe("_assign", "@me", ME), ME);
  });

  test("lists resolve item by item", () => {
    assert.deepEqual(resolveAtMe("owner", ["@me", "b@x", "%@me%"], ME), [
      ME,
      "b@x",
      `%${ME}%`,
    ]);
    assert.deepEqual(resolveAtMe("_assign", ["%@me%"], ME), [EXACT]);
  });

  const UNCHANGED = ["%@me", "@me%", "%@ME%", '%"@me"', "me", "", null, 3];
  for (const value of UNCHANGED) {
    test(`${JSON.stringify(value)} is left alone`, () => {
      assert.equal(resolveAtMe("_assign", value, ME), value);
    });
  }
});
