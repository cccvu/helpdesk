/**
 * Pure logic behind list rows: which cells filter, what a click on a row or
 * on a filter value means, and the grid every row and the header share.
 *
 * Plain ESM with no imports, so `node --test` runs its tests with no build
 * step: node --test src/components/listRowActions.test.mjs
 */

/**
 * @typedef {{ key: string, type?: string, width?: number | string }} Column
 * @typedef {"title" | "filter" | "none"} CellAction
 * @typedef {[string, string, unknown]} Condition
 * @typedef {{ button: number, metaKey?: boolean, ctrlKey?: boolean,
 *   shiftKey?: boolean, altKey?: boolean }} ClickLike
 */

/**
 * Column types whose values filter on click. An allowlist: a type that is not
 * here never filters.
 * @type {ReadonlySet<string>}
 */
export const FILTER_TYPES = new Set([
  "Link",
  "Dynamic Link",
  "Select",
  "Check",
  "Date",
  "MultipleAvatar",
]);

/**
 * @param {unknown} v
 * @returns {boolean}
 */
export function isEmptyValue(v) {
  return (
    v === null ||
    v === undefined ||
    v === "" ||
    v === "[]" ||
    (Array.isArray(v) && v.length === 0)
  );
}

/**
 * Assignee names from an `_assign` value: a JSON string, an array of names or
 * an array of `{ name }` objects. Anything else gives no names.
 * @param {unknown} v
 * @returns {string[]}
 */
export function parseAssignees(v) {
  let list = v;
  if (typeof v === "string") {
    try {
      list = JSON.parse(v);
    } catch {
      return [];
    }
  }
  if (!Array.isArray(list)) return [];
  return list
    .map((entry) => (entry && typeof entry === "object" ? entry.name : entry))
    .filter((name) => typeof name === "string" && name !== "");
}

/**
 * The key of the column that holds the row's link: `preferred` when a column
 * has it, otherwise the first column's.
 * @param {Column[]} columns
 * @param {string} [preferred]
 * @returns {string | undefined}
 */
export function resolveTitleKey(columns, preferred) {
  if (columns.some((column) => column.key === preferred)) return preferred;
  return columns[0]?.key;
}

/**
 * @param {Column} column
 * @param {unknown} value
 * @param {{ titleKey?: string, inlineFilters: boolean }} options
 * @returns {CellAction}
 */
export function cellAction(column, value, { titleKey, inlineFilters }) {
  if (column.key === titleKey) return "title";
  if (
    !inlineFilters ||
    !FILTER_TYPES.has(column.type) ||
    isEmptyValue(value) ||
    (column.type === "MultipleAvatar" && parseAssignees(value).length === 0)
  ) {
    return "none";
  }
  return "filter";
}

/**
 * Every cell's action in one row, keyed by column key: one `cellAction` per
 * cell, so an `_assign` value is parsed once per row render (issue 184).
 * @param {Column[]} columns
 * @param {Record<string, unknown>} row
 * @param {{ titleKey?: string, inlineFilters: boolean }} options
 * @returns {Record<string, CellAction>}
 */
export function rowCellActions(columns, row, options) {
  /** @type {Record<string, CellAction>} */
  const actions = {};
  for (const column of columns) {
    actions[column.key] = cellAction(column, row?.[column.key], options);
  }
  return actions;
}

/**
 * The filter a click on a cell's value applies, or null for none.
 * @param {Column} column
 * @param {unknown} value
 * @param {{ assignee?: string }} [options] the clicked avatar's name
 * @returns {Condition | null}
 */
export function cellCondition(column, value, { assignee } = {}) {
  if (column.type === "MultipleAvatar") {
    return assignee && parseAssignees(value).includes(assignee)
      ? [column.key, "LIKE", assigneeFilter(assignee)[2]]
      : null;
  }
  if (isEmptyValue(value)) return null;
  return [column.key, "=", value];
}

/**
 * What a click on a filter value means. `lastPointerType` is the value
 * button's last `pointerdown` pointerType: a click's own is missing in older
 * Safari and Firefox.
 * @param {ClickLike} e
 * @param {string} [lastPointerType]
 * @returns {"filter" | "open" | "new-tab" | "ignore"}
 */
export function valueClickIntent(e, lastPointerType) {
  if (lastPointerType === "touch") return "open";
  if (e.button === 1) return "new-tab";
  if (e.button !== 0) return "ignore";
  if (e.metaKey || e.ctrlKey) return "new-tab";
  if (e.shiftKey || e.altKey) return "ignore";
  return "filter";
}

/**
 * What a click on the row surface (outside its link and controls) means.
 * @param {ClickLike} e
 * @returns {"open" | "new-tab" | "ignore"}
 */
export function rowClickIntent(e) {
  if (e.button === 1 || (e.button === 0 && (e.metaKey || e.ctrlKey))) {
    return "new-tab";
  }
  if (e.button === 0 && !e.shiftKey && !e.altKey) return "open";
  return "ignore";
}

/**
 * The selected names that are not among `rows`, flat or grouped
 * (`{ group, rows }`), in selection order.
 * @param {Iterable<string>} selected
 * @param {Array<Record<string, any>>} rows
 * @param {string} [rowKey]
 * @returns {string[]}
 */
export function staleSelections(selected, rows, rowKey = "name") {
  const present = new Set();
  for (const item of rows) {
    // frappe-ui ListView's own test for a group.
    const isGroup = item?.group && Array.isArray(item.rows);
    for (const row of isGroup ? item.rows : [item]) {
      if (row) present.add(row[rowKey]);
    }
  }
  return [...selected].filter((name) => !present.has(name));
}

/**
 * frappe-ui's ListView `getGridTemplateColumns`, copied verbatim in behaviour.
 * @param {Array<{ width?: number | string }>} columns
 * @param {boolean} [withCheckbox]
 * @returns {string}
 */
export function gridTemplateColumns(columns, withCheckbox = true) {
  const checkBoxWidth = withCheckbox ? "14px " : "";
  const columnsWidth = columns
    .map((col) => {
      const width = col.width || 1;
      if (typeof width === "number") {
        return width + "fr";
      }
      return width;
    })
    .join(" ");
  return checkBoxWidth + columnsWidth;
}

/**
 * Attributes of a hover-only element in a row (a tooltip trigger): above the
 * stretched row link, so it gets the hover, while a click on it still opens
 * the row through ListViewRow's fallback. Add layout classes beside it
 * (`v-bind` or Vue's `mergeProps` concatenate `class`).
 */
export const ROW_PEEK_ATTRS = Object.freeze({
  "data-row-peek": "",
  class: "relative z-[2]",
});

/**
 * A value that filters on click, a pill above the row link. Its hover is
 * gray-4 so it still shows on a selected row's gray-3 hover, and its focus
 * ring sits outside the text (issue 184).
 */
export const FILTER_BUTTON_CLASS =
  "relative z-[2] inline-flex min-w-0 max-w-full items-center rounded px-1 text-start hover:bg-surface-gray-4 hover:text-ink-gray-9 active:bg-surface-gray-5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-5 focus-visible:ring-offset-1 focus-visible:ring-offset-[color:var(--surface-base)]";

/**
 * Opens a row through its link element for a click's intent: "open" clicks
 * the link (a RouterLink navigates in place), "new-tab" opens an anchor's
 * href in a new tab. Returns whether it did anything.
 * @param {{ click(): void, href?: string } | null | undefined} link
 * @param {string} intent from `rowClickIntent` or `valueClickIntent`
 * @param {(url: string, target: string, features: string) => unknown} [open]
 * @returns {boolean}
 */
export function openRowLink(
  link,
  intent,
  open = (url, target, features) => window.open(url, target, features)
) {
  if (!link) return false;
  if (intent === "open") {
    link.click();
    return true;
  }
  // A button row link (no rowRoute) has no URL to open in a new tab.
  if (intent === "new-tab" && typeof link.href === "string" && link.href) {
    open(link.href, "_blank", "noopener");
    return true;
  }
  return false;
}

/**
 * Columns for a phone-width list, without changing the saved view's widths:
 * the title column is capped at 55vw so the next columns stay reachable, and
 * an `auto` ID column gets a fixed 5rem. `fr` widths can't go in `min()`, so
 * a numeric or missing title width becomes 55vw.
 * @template {Column} C
 * @param {C[]} columns
 * @param {{ titleKey?: string, idKey?: string }} [keys]
 * @returns {C[]}
 */
export function phoneColumns(
  columns,
  { titleKey = "subject", idKey = "name" } = {}
) {
  return columns.map((column) => {
    const { key, width } = column;
    if (key === titleKey) {
      const capped =
        typeof width === "string" && width !== "" && width !== "auto"
          ? `min(${width}, 55vw)`
          : "55vw";
      return { ...column, width: capped };
    }
    if (key === idKey && width === "auto") return { ...column, width: "5rem" };
    return column;
  });
}

/**
 * Escapes LIKE's wildcards and its escape character with a backslash,
 * MariaDB's default LIKE escape.
 * @param {string} value
 * @returns {string}
 */
export function escapeLike(value) {
  return String(value).replace(/[\\%_]/g, (c) => "\\" + c);
}

/**
 * The filter for tickets assigned to exactly `email`: `_assign` is a JSON
 * list, so the quoted, escaped name matches only that user, never one whose
 * email merely contains it or differs at a `_` (issue 184).
 * @param {string} email
 * @returns {Condition}
 */
export function assigneeFilter(email) {
  return ["_assign", "like", `%"${escapeLike(email)}"%`];
}

/**
 * The value an `assigneeFilter` pattern holds, unescaped, for display; null
 * for any other pattern.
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
  return pattern.slice(2, -2).replace(/\\([\\%_])/g, "$1");
}

/**
 * Counts rows that arrived since the list last loaded (the "N new" pill) and
 * coalesces the reloads they cause. Call `event()` per new-row notice and
 * `reconnect()` after a socket reconnect (notices may be lost). Wrap every
 * reload in `startReload()` (false: one is in flight, and it is queued) and
 * `reloadSucceeded()` / `reloadFailed()`; true from those means notices came
 * during the reload, so run (or offer) exactly one more. `count` is the
 * notices not yet shown, or null when unknown. A success keeps only notices
 * that arrived after its start; a failure keeps everything (issue 173).
 * Any other list load (a filter, Reload) shows the new rows too: call
 * `startLoad()` as it starts, and the function it returns once it succeeds.
 * @returns {{
 *   readonly count: number | null,
 *   readonly reloading: boolean,
 *   event(): void,
 *   reconnect(): void,
 *   startReload(): boolean,
 *   reloadSucceeded(): boolean,
 *   reloadFailed(): boolean,
 *   startLoad(): () => void,
 * }}
 */
export function newRowsTracker() {
  let count = 0;
  let unknown = false;
  let inFlight = false;
  // Since the in-flight reload started: its result may lack these.
  let countSince = 0;
  let unknownSince = false;
  let again = false;
  // Monotonic, so a load knows what arrived after it started.
  let events = 0;
  let reconnects = 0;

  return {
    get count() {
      return unknown ? null : count;
    },
    get reloading() {
      return inFlight;
    },
    event() {
      events += 1;
      count += 1;
      if (inFlight) {
        countSince += 1;
        again = true;
      }
    },
    reconnect() {
      reconnects += 1;
      unknown = true;
      if (inFlight) {
        unknownSince = true;
        again = true;
      }
    },
    startReload() {
      if (inFlight) {
        again = true;
        return false;
      }
      inFlight = true;
      countSince = 0;
      unknownSince = false;
      again = false;
      return true;
    },
    reloadSucceeded() {
      if (!inFlight) return false;
      inFlight = false;
      count = countSince;
      unknown = unknownSince;
      const more = again;
      again = false;
      return more;
    },
    reloadFailed() {
      if (!inFlight) return false;
      inFlight = false;
      const more = again;
      again = false;
      return more;
    },
    startLoad() {
      const eventsAtStart = events;
      const reconnectsAtStart = reconnects;
      return () => {
        const after = events - eventsAtStart;
        count = Math.min(count, after);
        countSince = Math.min(countSince, after);
        if (reconnects === reconnectsAtStart) {
          unknown = false;
          unknownSince = false;
        }
      };
    },
  };
}
