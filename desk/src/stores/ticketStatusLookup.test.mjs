/**
 * Status lookups (issue 179). Run with:
 *   node --test src/stores/ticketStatusLookup.test.mjs
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { findStatus, portalFilterLabel } from "./ticketStatusLookup.js";

// "Replied" comes first, so a label-only lookup of "Open" would find it.
const statuses = [
  { name: "Replied", label_agent: "Replied", label_customer: "Open" },
  { name: "Open", label_agent: "Open", label_customer: "Submitted" },
  { name: "Closed", label_agent: "Done", label_customer: "Closed" },
];

describe("findStatus", () => {
  test("the name wins over another status's customer label", () => {
    assert.equal(findStatus(statuses, "Open").name, "Open");
  });

  test("an agent label finds its status", () => {
    assert.equal(findStatus(statuses, "Done").name, "Closed");
  });

  test("a customer label finds its status", () => {
    assert.equal(findStatus(statuses, "Submitted").name, "Open");
  });

  test("an unknown value or no statuses finds nothing", () => {
    assert.equal(findStatus(statuses, "Nope"), undefined);
    assert.equal(findStatus(undefined, "Open"), undefined);
  });
});

describe("portalFilterLabel", () => {
  test("a status shows its customer label", () => {
    assert.equal(portalFilterLabel(statuses, "status", "Open"), "Submitted");
    assert.equal(portalFilterLabel(statuses, "status", "Replied"), "Open");
  });

  test("an unknown status and other fields show the value", () => {
    assert.equal(portalFilterLabel(statuses, "status", "Nope"), "Nope");
    assert.equal(portalFilterLabel(statuses, "priority", "Open"), "Open");
  });
});
