/**
 * Truth tables for listRowActions.js. Run with:
 *   node --test src/components/listRowActions.test.mjs
 * The parent repo's heavy tests run it with the production image's Node.
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  FILTER_BUTTON_CLASS,
  FILTER_TYPES,
  ROW_PEEK_ATTRS,
  assigneeFilter,
  cellAction,
  cellCondition,
  escapeLike,
  gridTemplateColumns,
  isEmptyValue,
  likeContainsValue,
  newRowsTracker,
  openRowLink,
  parseAssignees,
  phoneColumns,
  resolveTitleKey,
  rowCellActions,
  rowClickIntent,
  staleSelections,
  valueClickIntent,
} from "./listRowActions.js";

const EMPTY = [null, undefined, "", "[]", []];
const ALL_TYPES = [
  "Link",
  "Dynamic Link",
  "Select",
  "Check",
  "Date",
  "MultipleAvatar",
  "Data",
  "Datetime",
  "Small Text",
  "Int",
  "Rating",
  "status",
  undefined,
];
const NON_EMPTY = {
  Link: "Acme",
  "Dynamic Link": "Acme",
  Select: "Open",
  Check: 1,
  Date: "2026-10-01",
  MultipleAvatar: '["a@x"]',
  Data: "text",
  Datetime: "2026-10-01 10:00:00",
  "Small Text": "text",
  Int: 3,
  Rating: 0.8,
  status: "Open",
  undefined: "value",
};

describe("FILTER_TYPES", () => {
  test("is exactly the allowlist", () => {
    assert.deepEqual(
      [...FILTER_TYPES].sort(),
      [
        "Check",
        "Date",
        "Dynamic Link",
        "Link",
        "MultipleAvatar",
        "Select",
      ].sort()
    );
  });
});

describe("isEmptyValue", () => {
  for (const v of EMPTY) {
    test(`${JSON.stringify(v)} is empty`, () => {
      assert.equal(isEmptyValue(v), true);
    });
  }
  for (const v of [0, false, "0", " ", "a", ["a"], '["a"]', {}, "null"]) {
    test(`${JSON.stringify(v)} is not empty`, () => {
      assert.equal(isEmptyValue(v), false);
    });
  }
});

describe("parseAssignees", () => {
  const cases = [
    ['["a@x"]', ["a@x"]],
    ['["a@x","b@x"]', ["a@x", "b@x"]],
    ["[]", []],
    [
      ["a@x", "b@x"],
      ["a@x", "b@x"],
    ],
    [
      [{ name: "a@x" }, { name: "b@x", image: null }],
      ["a@x", "b@x"],
    ],
    ['[{"name":"a@x"}]', ["a@x"]],
    [
      ["a@x", { name: "b@x" }],
      ["a@x", "b@x"],
    ],
    [[], []],
    // Invalid input gives no names.
    ["a@x", []],
    ["not json", []],
    ['["a@x"', []],
    ["null", []],
    ['{"name":"a@x"}', []],
    ['"a@x"', []],
    [null, []],
    [undefined, []],
    [42, []],
    [{ name: "a@x" }, []],
    [[null, 1, "", {}, { name: 3 }, { name: "" }, "a@x"], ["a@x"]],
  ];
  for (const [input, expected] of cases) {
    const name = `${JSON.stringify(input)} → ${JSON.stringify(expected)}`;
    test(name, () => {
      assert.deepEqual(parseAssignees(input), expected);
    });
  }
});

describe("resolveTitleKey", () => {
  const columns = [{ key: "name" }, { key: "subject" }, { key: "status" }];
  test("the preferred key when a column has it", () => {
    assert.equal(resolveTitleKey(columns, "subject"), "subject");
  });
  test("column 0 when no column has the preferred key", () => {
    assert.equal(resolveTitleKey(columns, "title"), "name");
  });
  test("column 0 when nothing is preferred", () => {
    assert.equal(resolveTitleKey(columns), "name");
    assert.equal(resolveTitleKey(columns, undefined), "name");
  });
  test("undefined with no columns", () => {
    assert.equal(resolveTitleKey([], "subject"), undefined);
    assert.equal(resolveTitleKey([]), undefined);
  });
});

describe("cellAction", () => {
  const on = { titleKey: "subject", inlineFilters: true };
  const off = { titleKey: "subject", inlineFilters: false };

  for (const type of ALL_TYPES) {
    const column = { key: "field", type };
    const filters = FILTER_TYPES.has(type);
    test(`${type}: non-empty → ${filters ? "filter" : "none"}`, () => {
      assert.equal(
        cellAction(column, NON_EMPTY[type], on),
        filters ? "filter" : "none"
      );
    });
    for (const v of EMPTY) {
      test(`${type}: ${JSON.stringify(v)} → none`, () => {
        assert.equal(cellAction(column, v, on), "none");
      });
    }
    test(`${type}: inlineFilters false → none`, () => {
      assert.equal(cellAction(column, NON_EMPTY[type], off), "none");
    });
    test(`${type}: the title column → title, whatever the value`, () => {
      const title = { key: "subject", type };
      assert.equal(cellAction(title, NON_EMPTY[type], on), "title");
      assert.equal(cellAction(title, NON_EMPTY[type], off), "title");
      assert.equal(cellAction(title, null, on), "title");
    });
  }

  test("column 0 is the title when it is the resolved title key", () => {
    const columns = [
      { key: "name", type: "Link" },
      { key: "status", type: "Select" },
    ];
    const titleKey = resolveTitleKey(columns, "subject");
    const opts = { titleKey, inlineFilters: true };
    assert.equal(cellAction(columns[0], "42", opts), "title");
    assert.equal(cellAction(columns[1], "Open", opts), "filter");
  });

  test("a MultipleAvatar value with no names → none", () => {
    const column = { key: "_assign", type: "MultipleAvatar" };
    for (const v of ["not json", "null", "{}", '["",null]', [{}], 7]) {
      assert.equal(cellAction(column, v, on), "none", JSON.stringify(v));
    }
    assert.equal(cellAction(column, [{ name: "a@x" }], on), "filter");
    assert.equal(cellAction(column, ["a@x"], on), "filter");
  });

  test("Check 0 is a value, so it filters", () => {
    assert.equal(cellAction({ key: "c", type: "Check" }, 0, on), "filter");
  });
});

describe("cellCondition", () => {
  const avatar = { key: "_assign", type: "MultipleAvatar" };

  test("a value filters with =", () => {
    for (const type of ALL_TYPES.filter((t) => t !== "MultipleAvatar")) {
      const column = { key: "field", type };
      assert.deepEqual(cellCondition(column, NON_EMPTY[type]), [
        "field",
        "=",
        NON_EMPTY[type],
      ]);
    }
    assert.deepEqual(cellCondition({ key: "c", type: "Check" }, 0), [
      "c",
      "=",
      0,
    ]);
  });

  test("an empty value gives no condition", () => {
    for (const type of ALL_TYPES) {
      for (const v of EMPTY) {
        assert.equal(
          cellCondition({ key: "field", type }, v, { assignee: "a@x" }),
          null,
          `${type} ${JSON.stringify(v)}`
        );
      }
    }
  });

  test("an avatar filters LIKE its own name", () => {
    const value = '["a@x","b@x"]';
    assert.deepEqual(cellCondition(avatar, value, { assignee: "b@x" }), [
      "_assign",
      "LIKE",
      '%"b@x"%',
    ]);
    assert.deepEqual(
      cellCondition(avatar, [{ name: "a@x" }], { assignee: "a@x" }),
      ["_assign", "LIKE", '%"a@x"%']
    );
    assert.deepEqual(cellCondition(avatar, ["a@x"], { assignee: "a@x" }), [
      "_assign",
      "LIKE",
      '%"a@x"%',
    ]);
  });

  test('regression: never %["a@x"]% (the JSON string as the assignee)', () => {
    const value = '["a@x"]';
    assert.equal(cellCondition(avatar, value, { assignee: value }), null);
    assert.equal(cellCondition(avatar, value), null);
    assert.equal(cellCondition(avatar, value, {}), null);
    assert.equal(cellCondition(avatar, value, { assignee: "" }), null);
    assert.deepEqual(cellCondition(avatar, value, { assignee: "a@x" }), [
      "_assign",
      "LIKE",
      '%"a@x"%',
    ]);
  });

  test('an assignee that is not in the value, or "null", gives none', () => {
    assert.equal(cellCondition(avatar, '["a@x"]', { assignee: "c@x" }), null);
    assert.equal(cellCondition(avatar, '["a@x"]', { assignee: "null" }), null);
    assert.equal(cellCondition(avatar, '["a@x"]', { assignee: null }), null);
    assert.equal(cellCondition(avatar, "not json", { assignee: "a@x" }), null);
  });
});

describe("valueClickIntent", () => {
  const MODIFIERS = [
    ["none", {}],
    ["meta", { metaKey: true }],
    ["ctrl", { ctrlKey: true }],
    ["shift", { shiftKey: true }],
    ["alt", { altKey: true }],
    ["meta+shift", { metaKey: true, shiftKey: true }],
    ["ctrl+alt", { ctrlKey: true, altKey: true }],
  ];
  const POINTERS = ["touch", "mouse", "pen", undefined];
  // The interaction spec, written out: [button, modifiers, intent for each
  // of POINTERS].
  const EXPECTED = [
    [0, "none", ["open", "filter", "filter", "filter"]],
    [0, "meta", ["open", "new-tab", "new-tab", "new-tab"]],
    [0, "ctrl", ["open", "new-tab", "new-tab", "new-tab"]],
    [0, "shift", ["open", "ignore", "ignore", "ignore"]],
    [0, "alt", ["open", "ignore", "ignore", "ignore"]],
    [0, "meta+shift", ["open", "new-tab", "new-tab", "new-tab"]],
    [0, "ctrl+alt", ["open", "new-tab", "new-tab", "new-tab"]],
    [1, "none", ["open", "new-tab", "new-tab", "new-tab"]],
    [1, "meta", ["open", "new-tab", "new-tab", "new-tab"]],
    [1, "ctrl", ["open", "new-tab", "new-tab", "new-tab"]],
    [1, "shift", ["open", "new-tab", "new-tab", "new-tab"]],
    [1, "alt", ["open", "new-tab", "new-tab", "new-tab"]],
    [1, "meta+shift", ["open", "new-tab", "new-tab", "new-tab"]],
    [1, "ctrl+alt", ["open", "new-tab", "new-tab", "new-tab"]],
    [2, "none", ["open", "ignore", "ignore", "ignore"]],
    [2, "meta", ["open", "ignore", "ignore", "ignore"]],
    [2, "ctrl", ["open", "ignore", "ignore", "ignore"]],
    [2, "shift", ["open", "ignore", "ignore", "ignore"]],
    [2, "alt", ["open", "ignore", "ignore", "ignore"]],
    [2, "meta+shift", ["open", "ignore", "ignore", "ignore"]],
    [2, "ctrl+alt", ["open", "ignore", "ignore", "ignore"]],
  ];

  test("the table covers every button and modifier", () => {
    assert.equal(EXPECTED.length, 3 * MODIFIERS.length);
  });

  const mods = Object.fromEntries(MODIFIERS);
  for (const [button, label, intents] of EXPECTED) {
    POINTERS.forEach((pointer, i) => {
      const want = intents[i];
      test(`button ${button}, ${label}, ${pointer} → ${want}`, () => {
        assert.equal(
          valueClickIntent({ button, ...mods[label] }, pointer),
          want
        );
      });
    });
  }

  test("spot checks of the spec", () => {
    assert.equal(valueClickIntent({ button: 0 }, "mouse"), "filter");
    assert.equal(valueClickIntent({ button: 0 }, undefined), "filter");
    assert.equal(valueClickIntent({ button: 0 }), "filter");
    assert.equal(valueClickIntent({ button: 0 }, "touch"), "open");
    assert.equal(valueClickIntent({ button: 0, metaKey: true }), "new-tab");
    assert.equal(valueClickIntent({ button: 0, ctrlKey: true }), "new-tab");
    assert.equal(valueClickIntent({ button: 1 }, "mouse"), "new-tab");
    assert.equal(valueClickIntent({ button: 0, shiftKey: true }), "ignore");
    assert.equal(valueClickIntent({ button: 0, altKey: true }), "ignore");
    assert.equal(valueClickIntent({ button: 2 }, "mouse"), "ignore");
    assert.equal(valueClickIntent({ button: 0 }, "pen"), "filter");
  });
});

describe("rowClickIntent", () => {
  const cases = [
    [{ button: 0 }, "open"],
    [{ button: 0, metaKey: true }, "new-tab"],
    [{ button: 0, ctrlKey: true }, "new-tab"],
    [{ button: 0, metaKey: true, shiftKey: true }, "new-tab"],
    [{ button: 0, ctrlKey: true, altKey: true }, "new-tab"],
    [{ button: 0, shiftKey: true }, "ignore"],
    [{ button: 0, altKey: true }, "ignore"],
    [{ button: 0, shiftKey: true, altKey: true }, "ignore"],
    [{ button: 1 }, "new-tab"],
    [{ button: 1, shiftKey: true }, "new-tab"],
    [{ button: 1, metaKey: true }, "new-tab"],
    [{ button: 2 }, "ignore"],
    [{ button: 2, metaKey: true }, "ignore"],
    [{ button: 2, ctrlKey: true }, "ignore"],
    [{ button: 3 }, "ignore"],
    [{ button: 4 }, "ignore"],
  ];
  for (const [e, want] of cases) {
    test(`${JSON.stringify(e)} → ${want}`, () => {
      assert.equal(rowClickIntent(e), want);
    });
  }
});

describe("staleSelections", () => {
  const flat = [{ name: "1" }, { name: "2" }, { name: "3" }];
  const grouped = [
    { group: { label: "Draft" }, rows: [{ name: "1" }, { name: "2" }] },
    { group: { label: "Published" }, rows: [{ name: "3" }] },
    { group: { label: "Archived" }, rows: [] },
  ];

  for (const [label, rows] of [
    ["flat", flat],
    ["grouped", grouped],
  ]) {
    test(`${label}: names no longer in the rows`, () => {
      assert.deepEqual(staleSelections(new Set(["2", "5", "4"]), rows), [
        "5",
        "4",
      ]);
    });
    test(`${label}: nothing when every selection is shown`, () => {
      assert.deepEqual(staleSelections(new Set(["1", "3"]), rows), []);
    });
    test(`${label}: empty selection`, () => {
      assert.deepEqual(staleSelections(new Set(), rows), []);
    });
  }

  test("no rows: every selection", () => {
    assert.deepEqual(staleSelections(new Set(["1", "2"]), []), ["1", "2"]);
  });

  test("an array selection works too", () => {
    assert.deepEqual(staleSelections(["1", "9"], flat), ["9"]);
  });

  test("a custom row key", () => {
    const rows = [{ id: "a" }, { id: "b" }];
    assert.deepEqual(staleSelections(new Set(["a", "c"]), rows, "id"), ["c"]);
    assert.deepEqual(
      staleSelections(new Set(["a", "c"]), [{ group: "g", rows }], "id"),
      ["c"]
    );
  });

  test("names are compared exactly", () => {
    assert.deepEqual(staleSelections(new Set(["1"]), [{ name: 1 }]), ["1"]);
  });
});

describe("gridTemplateColumns", () => {
  // frappe-ui 1.0.0-beta.24 src/components/ListView/utils.js, verbatim.
  function getGridTemplateColumns(columns, withCheckbox = true) {
    let checkBoxWidth = withCheckbox ? "14px " : "";
    let columnsWidth = columns
      .map((col) => {
        let width = col.width || 1;
        if (typeof width === "number") {
          return width + "fr";
        }
        return width;
      })
      .join(" ");
    return checkBoxWidth + columnsWidth;
  }

  const cases = [
    [],
    [{}],
    [{ width: 2 }],
    [{ width: 0.5 }],
    [{ width: 0 }],
    [{ width: "10rem" }],
    [{ width: "120px" }],
    [{ width: "" }],
    [{ width: null }],
    [{ width: 3 }, { width: "8rem" }, {}, { width: 1.5 }, { width: "auto" }],
  ];
  for (const columns of cases) {
    for (const withCheckbox of [true, false]) {
      test(`${JSON.stringify(columns)}, checkbox ${withCheckbox}`, () => {
        assert.equal(
          gridTemplateColumns(columns, withCheckbox),
          getGridTemplateColumns(columns, withCheckbox)
        );
      });
    }
  }

  test("the checkbox column is on by default", () => {
    assert.equal(gridTemplateColumns([{ width: 2 }]), "14px 2fr");
    assert.equal(
      gridTemplateColumns([{ width: 2 }, { width: "8rem" }, {}], false),
      "2fr 8rem 1fr"
    );
  });
});

describe("rowCellActions", () => {
  const columns = [
    { key: "subject", type: "Data" },
    { key: "status", type: "Select" },
    { key: "_assign", type: "MultipleAvatar" },
    { key: "modified", type: "Datetime" },
  ];
  const opts = { titleKey: "subject", inlineFilters: true };

  test("one action per column, as cellAction gives it", () => {
    const row = { subject: "Hi", status: "Open", _assign: '["a@x"]' };
    assert.deepEqual(rowCellActions(columns, row, opts), {
      subject: "title",
      status: "filter",
      _assign: "filter",
      modified: "none",
    });
  });

  test("empty values and inline filters off", () => {
    const row = { subject: "", status: "", _assign: "[]" };
    assert.deepEqual(rowCellActions(columns, row, opts), {
      subject: "title",
      status: "none",
      _assign: "none",
      modified: "none",
    });
    assert.deepEqual(
      rowCellActions(
        columns,
        { status: "Open" },
        { ...opts, inlineFilters: false }
      ),
      { subject: "title", status: "none", _assign: "none", modified: "none" }
    );
  });
});

describe("ROW_PEEK_ATTRS and FILTER_BUTTON_CLASS", () => {
  test("peek attrs: the marker the row fallback reads, above the row link", () => {
    assert.deepEqual(
      { ...ROW_PEEK_ATTRS },
      {
        "data-row-peek": "",
        class: "relative z-[2]",
      }
    );
    assert.ok(Object.isFrozen(ROW_PEEK_ATTRS));
  });

  const classes = new Set(FILTER_BUTTON_CLASS.split(/\s+/));
  test("the filter pill sits above the row link", () => {
    for (const c of ["relative", "z-[2]"]) assert.ok(classes.has(c), c);
  });
  test("its hover still shows on a selected row's gray-3 hover", () => {
    assert.ok(classes.has("hover:bg-surface-gray-4"));
    assert.ok(classes.has("active:bg-surface-gray-5"));
    assert.ok(!classes.has("hover:bg-surface-gray-3"));
  });
  test("its focus ring is outside the text", () => {
    assert.ok(classes.has("focus-visible:ring-2"));
    assert.ok(classes.has("focus-visible:ring-offset-1"));
    assert.ok(![...classes].some((c) => c.includes("ring-inset")));
  });
});

describe("openRowLink", () => {
  function fakeLink(href) {
    const link = {
      clicks: 0,
      click() {
        link.clicks += 1;
      },
    };
    if (href !== undefined) link.href = href;
    return link;
  }
  function recorder() {
    const calls = [];
    return { calls, open: (...args) => calls.push(args) };
  }

  test("open clicks the link, anchor or button", () => {
    for (const href of ["http://x/t/1", undefined]) {
      const link = fakeLink(href);
      const r = recorder();
      assert.equal(openRowLink(link, "open", r.open), true);
      assert.equal(link.clicks, 1);
      assert.deepEqual(r.calls, []);
    }
  });

  test("new-tab opens an anchor's href, without opener", () => {
    const link = fakeLink("http://x/t/1");
    const r = recorder();
    assert.equal(openRowLink(link, "new-tab", r.open), true);
    assert.deepEqual(r.calls, [["http://x/t/1", "_blank", "noopener"]]);
    assert.equal(link.clicks, 0);
  });

  test("new-tab on a button link (no URL) does nothing", () => {
    for (const href of [undefined, ""]) {
      const link = fakeLink(href);
      const r = recorder();
      assert.equal(openRowLink(link, "new-tab", r.open), false);
      assert.deepEqual(r.calls, []);
      assert.equal(link.clicks, 0);
    }
  });

  test("other intents and a missing link do nothing", () => {
    for (const intent of ["ignore", "filter", undefined]) {
      const link = fakeLink("http://x/t/1");
      const r = recorder();
      assert.equal(openRowLink(link, intent, r.open), false);
      assert.equal(link.clicks, 0);
      assert.deepEqual(r.calls, []);
    }
    for (const link of [null, undefined]) {
      assert.equal(
        openRowLink(link, "open", () => assert.fail()),
        false
      );
      assert.equal(
        openRowLink(link, "new-tab", () => assert.fail()),
        false
      );
    }
  });
});

describe("phoneColumns", () => {
  const cases = [
    // [title width, expected]
    ["25rem", "min(25rem, 55vw)"],
    ["120px", "min(120px, 55vw)"],
    [2, "55vw"],
    [undefined, "55vw"],
    ["", "55vw"],
    ["auto", "55vw"],
  ];
  for (const [width, want] of cases) {
    test(`subject ${JSON.stringify(width)} → ${want}`, () => {
      const out = phoneColumns([{ key: "subject", width }]);
      assert.equal(out[0].width, want);
    });
  }

  test("an auto ID is 5rem; any other ID width is kept", () => {
    assert.equal(
      phoneColumns([{ key: "name", width: "auto" }])[0].width,
      "5rem"
    );
    assert.equal(
      phoneColumns([{ key: "name", width: "7rem" }])[0].width,
      "7rem"
    );
    assert.equal(phoneColumns([{ key: "name", width: 1 }])[0].width, 1);
    assert.equal(phoneColumns([{ key: "name" }])[0].width, undefined);
  });

  test("other columns are the same objects; the input is not changed", () => {
    const columns = [
      { key: "name", width: "auto", label: "ID" },
      { key: "subject", width: "25rem", label: "Subject" },
      { key: "status", width: "8rem" },
      { key: "_assign", width: "auto" },
    ];
    const before = JSON.stringify(columns);
    const out = phoneColumns(columns);
    assert.equal(JSON.stringify(columns), before);
    assert.deepEqual(out, [
      { key: "name", width: "5rem", label: "ID" },
      { key: "subject", width: "min(25rem, 55vw)", label: "Subject" },
      { key: "status", width: "8rem" },
      { key: "_assign", width: "auto" },
    ]);
    assert.equal(out[2], columns[2]);
    assert.equal(out[3], columns[3]);
    assert.notEqual(out[0], columns[0]);
  });

  test("custom title and ID keys", () => {
    const out = phoneColumns(
      [
        { key: "title", width: "30rem" },
        { key: "subject", width: "25rem" },
        { key: "id", width: "auto" },
      ],
      { titleKey: "title", idKey: "id" }
    );
    assert.deepEqual(
      out.map((c) => c.width),
      ["min(30rem, 55vw)", "25rem", "5rem"]
    );
  });

  test("no columns", () => {
    assert.deepEqual(phoneColumns([]), []);
  });
});

describe("assigneeFilter, escapeLike and likeContainsValue", () => {
  const ESCAPES = [
    ["a@x.org", "a@x.org"],
    ["e5_a@x.org", "e5\\_a@x.org"],
    ["100%@x", "100\\%@x"],
    ["back\\slash@x", "back\\\\slash@x"],
    ["_%\\", "\\_\\%\\\\"],
    ["\\_", "\\\\\\_"],
    ["", ""],
  ];
  for (const [raw, escaped] of ESCAPES) {
    test(`escapeLike ${JSON.stringify(raw)} → ${JSON.stringify(escaped)}`, () => {
      assert.equal(escapeLike(raw), escaped);
    });
  }

  test("an exact, quoted and escaped LIKE on _assign", () => {
    assert.deepEqual(assigneeFilter("a@x.org"), [
      "_assign",
      "like",
      '%"a@x.org"%',
    ]);
    assert.deepEqual(assigneeFilter("e5_a@x.org"), [
      "_assign",
      "like",
      '%"e5\\_a@x.org"%',
    ]);
  });

  test("round trip: likeContainsValue gives back the email", () => {
    for (const [raw] of ESCAPES) {
      assert.equal(likeContainsValue(assigneeFilter(raw)[2]), raw);
    }
    assert.equal(likeContainsValue('%"a"b@x"%'), 'a"b@x');
  });

  test("cellCondition uses the same pattern", () => {
    const column = { key: "_assign", type: "MultipleAvatar" };
    assert.deepEqual(
      cellCondition(column, '["e5_a@x.org"]', { assignee: "e5_a@x.org" }),
      ["_assign", "LIKE", '%"e5\\_a@x.org"%']
    );
  });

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

  test("likeContainsValue of an empty quoted value", () => {
    assert.equal(likeContainsValue('%""%'), "");
  });

  test("a lone or unknown escape is kept", () => {
    assert.equal(likeContainsValue('%"a\\b"%'), "a\\b");
    assert.equal(likeContainsValue('%"a\\"%'), "a\\");
  });
});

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

  test("trackers are independent", () => {
    const a = newRowsTracker();
    const b = newRowsTracker();
    a.event();
    assert.equal(a.count, 1);
    assert.equal(b.count, 0);
  });
});
