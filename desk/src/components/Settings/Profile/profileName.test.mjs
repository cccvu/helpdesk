/**
 * Profile name-save rules. Run with:
 *   node --test src/components/Settings/Profile/profileName.test.mjs
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { normalizeName, planNameSave } from "./profileName.js";

describe("normalizeName", () => {
  test("trims and collapses spaces, tabs and newlines", () => {
    assert.equal(normalizeName("  Jane \t  Mary\nDoe  "), "Jane Mary Doe");
  });

  test("an empty, blank or missing value is empty", () => {
    for (const value of ["", "   ", "\t\n", null, undefined]) {
      assert.equal(normalizeName(value), "");
    }
  });
});

describe("planNameSave", () => {
  test("a blank name is refused, not saved", () => {
    for (const draft of ["", "   ", undefined]) {
      assert.deepEqual(planNameSave(draft, "Jane Doe"), { action: "empty" });
    }
  });

  test("the current name, however spaced, closes without saving", () => {
    assert.deepEqual(planNameSave("  Jane   Doe ", "Jane Doe"), {
      action: "unchanged",
    });
  });

  test("first word is the first name, the rest the last name", () => {
    assert.deepEqual(planNameSave("Mary Ann Smith", "Jane Doe"), {
      action: "save",
      fields: { first_name: "Mary", middle_name: "", last_name: "Ann Smith" },
    });
  });

  test("a single word leaves the last name empty", () => {
    assert.deepEqual(planNameSave("Cher", "Jane Doe"), {
      action: "save",
      fields: { first_name: "Cher", middle_name: "", last_name: "" },
    });
  });

  test("the middle name is always cleared, so first + last is the full name", () => {
    const plan = planNameSave("Jane Q Doe", "Jane Quincy Doe");
    assert.equal(plan.fields.middle_name, "");
    assert.equal(
      [plan.fields.first_name, plan.fields.last_name].join(" "),
      "Jane Q Doe"
    );
  });

  test("a stored name with extra spaces is saved tidied", () => {
    assert.equal(planNameSave("Jane Doe", "Jane  Doe").action, "save");
  });
});
