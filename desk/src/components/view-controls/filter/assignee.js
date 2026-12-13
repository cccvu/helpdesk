/**
 * How a filter on `_assign` (a JSON list of quoted user names) means "assigned
 * to exactly this user", and how such a filter is shown. The server resolves
 * `@me` by the same rule: `_resolve_at_me` in helpdesk/api/doc.py (issue 184).
 *
 * Plain ESM with no imports, so `node --test` runs its tests with no build
 * step: node --test src/components/view-controls/filter/assignee.test.mjs
 */

/** @typedef {[string, string, unknown]} Condition */

/** The current user as an exact assignee; the server resolves it. */
export const AT_ME_ASSIGNEE = '%"@me"%';

/**
 * The filter for tickets assigned to exactly `email`. The list API matches it
 * exactly (`handle_exact_assign_filter` in helpdesk/api/doc.py); anywhere else
 * it is a plain LIKE, where `_` matches any one character (issue 184).
 * @param {string} email
 * @returns {Condition}
 */
export function assigneeFilter(email) {
  return ["_assign", "like", `%"${email}"%`];
}

/**
 * The value an `assigneeFilter` pattern holds, for display; null for any
 * other pattern.
 * @param {unknown} pattern
 * @returns {string | null}
 */
export function likeContainsValue(pattern) {
  if (
    typeof pattern !== "string" ||
    pattern.length < 4 ||
    !pattern.startsWith('%"') ||
    !pattern.endsWith('"%')
  ) {
    return null;
  }
  return pattern.slice(2, -2);
}

/**
 * The LIKE pattern a typed filter value becomes on `_assign`: one exact
 * assignee, as a click on an avatar filters. Null when the rule does not
 * apply (another field or operator, or a value with its own `%`).
 * @param {string} fieldname
 * @param {string} operator a UI operator, such as "like" or "not like"
 * @param {unknown} value
 * @returns {string | null}
 */
export function exactAssigneeValue(fieldname, operator, value) {
  if (
    fieldname !== "_assign" ||
    !String(operator).includes("like") ||
    typeof value !== "string" ||
    value.includes("%")
  ) {
    return null;
  }
  return assigneeFilter(value)[2];
}

/**
 * The plain email an exact-assignee value shows as; null when `value` is not
 * one, so the caller falls back to its own display.
 * @param {string} fieldname
 * @param {unknown} value
 * @returns {string | null}
 */
export function assigneeDisplayValue(fieldname, value) {
  return fieldname === "_assign" ? likeContainsValue(value) : null;
}

/**
 * A filter value with `@me` resolved to `user`, as the server does for list
 * queries: on `_assign` both `%"@me"%` and the legacy `%@me%` (the standard
 * views store it) mean one exact assignee. Lists resolve item by item.
 * @param {string} field
 * @param {unknown} value
 * @param {string} user
 * @returns {unknown}
 */
export function resolveAtMe(field, value, user) {
  if (Array.isArray(value)) {
    return value.map((v) => resolveAtMe(field, v, user));
  }
  if (value === "@me") return user;
  if (value === AT_ME_ASSIGNEE || (value === "%@me%" && field === "_assign")) {
    return assigneeFilter(user)[2];
  }
  if (value === "%@me%") return `%${user}%`;
  return value;
}
