/**
 * Ticket status lookups, plain ESM so `node --test` runs them with no build:
 * node --test src/stores/ticketStatusLookup.test.mjs
 */

/**
 * The status a stored value or label names. A ticket stores the status name,
 * and a customer label can equal another status's name, so the name wins and
 * the labels are the fallback (issue 179).
 */
export function findStatus(statuses, value) {
  return (
    statuses?.find((s) => (s.name ?? s.label_agent) === value) ??
    statuses?.find(
      (s) => s.label_agent === value || s.label_customer === value
    )
  );
}

/** A filter value as the customer portal shows it: a status's customer label. */
export function portalFilterLabel(statuses, field, value) {
  return field === "status"
    ? findStatus(statuses, value)?.label_customer ?? value
    : value;
}
