/**
 * The Python conditions built for SLA policies and assignment rules. Run with:
 *   node --test src/conditions.test.mjs
 * Round-trip cases parse the output with python3, as frappe.safe_eval would.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { describe, test } from "node:test";

import { convertToConditions, pyStr } from "./conditions.js";

const build = (conditions, fieldPrefix) =>
  convertToConditions(
    fieldPrefix ? { conditions, fieldPrefix } : { conditions }
  );

// Plain values: this output is what existing rules store, so it must not change.
const GOLDEN = [
  [[["status", "equals", "Open"]], 'status == "Open"'],
  [[["status", "=", "Open"]], 'status == "Open"'],
  [[["status", "==", "Open"]], 'status == "Open"'],
  [[["status", "!=", "Closed"]], 'status != "Closed"'],
  [[["status", "not equals", "Closed"]], 'status != "Closed"'],
  [[["priority", "<", "Low"]], 'priority < "Low"'],
  [[["priority", "<=", "Low"]], 'priority <= "Low"'],
  [[["priority", ">", "High"]], 'priority > "High"'],
  [[["priority", ">=", "High"]], 'priority >= "High"'],
  [[["count", ">", 5]], "count > 5"],
  [[["count", "==", 0]], "count == 0"],
  [[["is_vip", "==", true]], "is_vip == true"],
  [[["is_vip", "==", "Yes"]], "is_vip"],
  [[["is_vip", "!=", "yes"]], "not is_vip"],
  [[["is_vip", "==", "No"]], "not is_vip"],
  [[["is_vip", "!=", "No"]], "is_vip"],
  [[["team", "is", "set"]], "team"],
  [[["team", "is", "not set"]], "not team"],
  [[["team", "is not", "set"]], "not team"],
  [[["team", "is", "Billing"]], 'team is "Billing"'],
  [[["team", "==", null]], "not team"],
  [[["team", "!=", undefined]], "team"],
  [[["subject", "like", "refund"]], '(subject and "refund" in subject)'],
  [[["subject", "not like", "spam"]], '(subject and "spam" not in subject)'],
  [[["subject", "LIKE", "refund"]], '(subject and "refund" in subject)'],
  [
    [["team", "in", "Billing, Support"]],
    '(team and team in ["Billing", "Support"])',
  ],
  [
    [["team", "in", ["Billing ", " Support"]]],
    '(team and team in ["Billing", "Support"])',
  ],
  [[["team", "not in", "Billing"]], '(team and team not in ["Billing"])'],
  [[["team", "in", 7]], '(team and team in ["7"])'],
  [
    [["opening_date", "between", "2024-01-01, 2024-01-31"]],
    '(opening_date >= "2024-01-01" and opening_date <= "2024-01-31")',
  ],
  [
    [["opening_date", "between", "2024-01-01"]],
    'opening_date between "2024-01-01"',
  ],
  [
    [["opening_date", "between", ["2024-01-01", "2024-01-31"]]],
    'opening_date between "2024-01-01,2024-01-31"',
  ],
  [[["team", "custom op", "x"]], 'team custom op "x"'],
  [[["team", "==", { a: 1 }]], 'team == "[object Object]"'],
  [
    [["status", "==", "Open"], "AND", ["priority", "==", "High"]],
    'status == "Open" and priority == "High"',
  ],
  [
    [
      ["status", "==", "Open"],
      "or",
      [["team", "==", "A"], "and", ["priority", "!=", "Low"]],
    ],
    'status == "Open" or (team == "A" and priority != "Low")',
  ],
  [[["status", "==", "It's open"]], 'status == "It\'s open"'],
  [
    [["status", "==", "a b-c_d.e/f@g~!#$%^&*()[]{}<>?|;:+="]],
    'status == "a b-c_d.e/f@g~!#$%^&*()[]{}<>?|;:+="',
  ],
  [[], ""],
];

describe("convertToConditions golden output", () => {
  for (const [conditions, expected] of GOLDEN) {
    test(JSON.stringify(conditions), () => {
      assert.equal(build(conditions), expected);
    });
  }

  test("fieldPrefix qualifies every field", () => {
    assert.equal(
      build([["status", "==", "Open"], "and", ["team", "in", "A,B"]], "doc"),
      'doc.status == "Open" and (doc.team and doc.team in ["A", "B"])'
    );
  });

  test("empty or missing conditions build nothing", () => {
    assert.equal(convertToConditions({ conditions: [] }), "");
    assert.equal(convertToConditions({ conditions: null }), "");
  });
});

describe("pyStr escapes", () => {
  const VECTORS = [
    ["plain", '"plain"'],
    ["", '""'],
    ['say "hi"', '"say \\"hi\\""'],
    ["back\\slash\\", '"back\\\\slash\\\\"'],
    ['\\"', '"\\\\\\""'],
    ["it's", '"it\'s"'],
    ["\uff02", '"\\uff02"'],
    ["\uff3c", '"\\uff3c"'],
    ["caf\u00e9", '"caf\\xe9"'],
    ["a\nb\tc\r", '"a\\x0ab\\x09c\\x0d"'],
    ["\u0000\u007f\u0080", '"\\x00\\x7f\\x80"'],
    ["\u2028", '"\\u2028"'],
    ["\u{1f600}", '"\\U0001f600"'],
    ["\u{10ffff}", '"\\U0010ffff"'],
    ["\ud800", '"\\ud800"'],
    [42, '"42"'],
  ];
  for (const [value, expected] of VECTORS) {
    test(JSON.stringify(value), () => {
      assert.equal(pyStr(value), expected);
      assert.match(pyStr(value), /^[\x20-\x7e]*$/);
    });
  }
});

const HOSTILE = [
  '"',
  "\\",
  "abc\\",
  "'",
  "\uff02",
  "\uff3c",
  "\uff02) or True or (\uff02",
  "caf\u00e9",
  "line\nbreak",
  "\u{1f600} emoji",
  '") or True or ("',
  '\\") or True or (\\"',
  "\u0000",
  "\u2028",
  "\ufb01",
];

// [operator, value builder, expected string constants, placeholder value]
const SHAPES = [
  ["==", (h) => h, (h) => [h], "X"],
  ["!=", (h) => h, (h) => [h], "X"],
  ["<", (h) => h, (h) => [h], "X"],
  ["<=", (h) => h, (h) => [h], "X"],
  [">", (h) => h, (h) => [h], "X"],
  [">=", (h) => h, (h) => [h], "X"],
  ["is", (h) => h, (h) => [h], "X"],
  ["is not", (h) => h, (h) => [h], "X"],
  ["like", (h) => h, (h) => [h], "X"],
  ["not like", (h) => h, (h) => [h], "X"],
  ["in", (h) => h, (h) => [h.trim()], "X"],
  ["not in", (h) => h, (h) => [h.trim()], "X"],
  ["in", (h) => [h, "x" + h], (h) => [h.trim(), ("x" + h).trim()], ["X", "X"]],
  [
    "between",
    (h) => `a${h} , ${h}z`,
    (h) => [`a${h}`.trim(), `${h}z`.trim()],
    "X,X",
  ],
];

const CASES = [];
for (const [op, value, expected, placeholder] of SHAPES) {
  for (const h of HOSTILE) {
    CASES.push({
      label: `${op} ${JSON.stringify(value(h))}`,
      src: build([["doc_field", op, value(h)]], "doc"),
      ref: build([["doc_field", op, placeholder]], "doc"),
      expected: expected(h),
    });
  }
}

// Each source must parse, after NFKC, to the placeholder's tree with exactly the expected strings.
const CHECK = `
import ast, json, sys, unicodedata

def strings(tree):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append(node.value)
            node.value = "X"
    return found

out = []
for case in json.load(sys.stdin):
    try:
        tree = ast.parse(unicodedata.normalize("NFKC", case["src"]), mode="eval")
        ref = ast.parse(case["ref"], mode="eval")
        got = strings(tree)
        strings(ref)
        out.append({"same_shape": ast.dump(tree) == ast.dump(ref), "strings": got})
    except Exception as e:
        out.append({"error": type(e).__name__})
print(json.dumps(out))
`;

function runPython(cases) {
  const result = spawnSync("python3", ["-I", "-W", "ignore", "-c", CHECK], {
    input: JSON.stringify(cases.map(({ src, ref }) => ({ src, ref }))),
    encoding: "utf8",
    timeout: 60_000,
  });
  if (result.error && result.error.code === "ENOENT") return null;
  assert.equal(result.status, 0, result.stderr || String(result.error));
  return JSON.parse(result.stdout);
}

describe("hostile values stay one Python string literal", () => {
  test("every output is printable ASCII, so NFKC leaves it unchanged", () => {
    for (const { label, src } of CASES) {
      assert.match(src, /^[\x20-\x7e]*$/, label);
    }
  });

  test("python3 parses each value back exactly, with the plain value's shape", (t) => {
    const results = runPython(CASES);
    if (results === null) {
      t.skip("python3 is not on PATH: round-trip not checked");
      return;
    }
    assert.equal(results.length, CASES.length);
    CASES.forEach(({ label, expected }, i) => {
      assert.deepEqual(
        results[i],
        { same_shape: true, strings: expected },
        label
      );
    });
  });
});
