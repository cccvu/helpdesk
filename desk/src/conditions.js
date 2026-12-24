/**
 * Builds the Python condition string stored on SLA policies and assignment
 * rules from the condition editor's JSON. The server evaluates it with
 * frappe.safe_eval, which NFKC-normalizes the source before parsing it.
 *
 * Plain ESM with no imports, so `node --test` runs its tests with no build
 * step: node --test src/conditions.test.mjs
 */

/**
 * A double-quoted Python string literal for `value`. Only printable ASCII
 * stays as is, so NFKC can't turn any character into a quote or backslash.
 * @param {unknown} value
 * @returns {string}
 */
export function pyStr(value) {
  let out = '"';
  for (const ch of String(value)) {
    const cp = /** @type {number} */ (ch.codePointAt(0));
    if (ch === "\\" || ch === '"') {
      out += "\\" + ch;
    } else if (cp >= 0x20 && cp <= 0x7e) {
      out += ch;
    } else if (cp <= 0xff) {
      out += "\\x" + cp.toString(16).padStart(2, "0");
    } else if (cp <= 0xffff) {
      out += "\\u" + cp.toString(16).padStart(4, "0");
    } else {
      out += "\\U" + cp.toString(16).padStart(8, "0");
    }
  }
  return out + '"';
}

/**
 * @param {{ conditions: any[], fieldPrefix?: string }} options
 * @returns {string}
 */
export const convertToConditions = ({ conditions, fieldPrefix }) => {
  if (!conditions || conditions.length === 0) {
    return "";
  }

  /** @param {any} condition */
  const processCondition = (condition) => {
    if (typeof condition === "string") {
      return condition.toLowerCase();
    }

    if (Array.isArray(condition)) {
      // Nested condition group
      if (Array.isArray(condition[0])) {
        const nestedStr = convertToConditions({
          conditions: condition,
          fieldPrefix,
        });
        return `(${nestedStr})`;
      }

      // Simple condition: [fieldname, operator, value]
      const [field, operator, value] = condition;
      const fieldAccess = fieldPrefix ? `${fieldPrefix}.${field}` : field;

      /** @type {Record<string, string>} */
      const operatorMap = {
        equals: "==",
        "=": "==",
        "==": "==",
        "!=": "!=",
        "not equals": "!=",
        "<": "<",
        "<=": "<=",
        ">": ">",
        ">=": ">=",
        in: "in",
        "not in": "not in",
        like: "like",
        "not like": "not like",
        is: "is",
        "is not": "is not",
        between: "between",
      };

      let op = operatorMap[operator.toLowerCase()] || operator;

      if (
        (op === "==" || op === "!=") &&
        (String(value).toLowerCase() === "yes" ||
          String(value).toLowerCase() === "no")
      ) {
        let checkVal = String(value).toLowerCase() === "yes";
        if (op === "!=") {
          checkVal = !checkVal;
        }
        return checkVal ? fieldAccess : `not ${fieldAccess}`;
      }

      if (op === "is" && String(value).toLowerCase() === "set") {
        return fieldAccess;
      }
      if (
        (op === "is" && String(value).toLowerCase() === "not set") ||
        (op === "is not" && String(value).toLowerCase() === "set")
      ) {
        return `not ${fieldAccess}`;
      }

      if (op === "like") {
        return `(${fieldAccess} and ${pyStr(value)} in ${fieldAccess})`;
      }
      if (op === "not like") {
        return `(${fieldAccess} and ${pyStr(value)} not in ${fieldAccess})`;
      }

      if (
        op === "between" &&
        typeof value === "string" &&
        value.includes(",")
      ) {
        const [start, end] = value.split(",").map((v) => v.trim());
        return `(${fieldAccess} >= ${pyStr(
          start
        )} and ${fieldAccess} <= ${pyStr(end)})`;
      }

      let valueStr = "";
      if (op === "in" || op === "not in") {
        /** @type {string[]} */
        let items;
        if (Array.isArray(value)) {
          items = value.map((v) => pyStr(String(v).trim()));
        } else if (typeof value === "string") {
          items = value.split(",").map((v) => pyStr(v.trim()));
        } else {
          items = [pyStr(String(value).trim())];
        }
        valueStr = `[${items.join(", ")}]`;
        return `(${fieldAccess} and ${fieldAccess} ${op} ${valueStr})`;
      }

      if (typeof value === "number" || typeof value === "boolean") {
        valueStr = String(value);
      } else if (value === null || value === undefined) {
        return op === "==" || op === "is" ? `not ${fieldAccess}` : fieldAccess;
      } else {
        valueStr = pyStr(value);
      }

      return `${fieldAccess} ${op} ${valueStr}`;
    }

    return "";
  };

  const parts = conditions.map(processCondition);
  return parts.join(" ");
};
