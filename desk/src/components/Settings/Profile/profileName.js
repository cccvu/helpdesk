/**
 * Name-save rules for the Profile page, plain ESM so `node --test` runs them
 * with no build: node --test src/components/Settings/Profile/profileName.test.mjs
 */

/** The typed name with outer spaces trimmed and inner runs of spaces collapsed. */
export function normalizeName(text) {
  return (text ?? "").trim().replace(/\s+/g, " ");
}

/**
 * What saving a typed name does:
 * - `{ action: "empty" }`: nothing to save; the user is told a name is needed.
 * - `{ action: "unchanged" }`: the editor closes without a request.
 * - `{ action: "save", fields }`: the User fields to set.
 */
export function planNameSave(draft, currentFullName) {
  const name = normalizeName(draft);
  if (!name) return { action: "empty" };
  if (name === currentFullName) return { action: "unchanged" };
  const [firstName, ...rest] = name.split(" ");
  return {
    action: "save",
    fields: {
      first_name: firstName,
      // The draft started from the full name, so it already holds any middle name.
      middle_name: "",
      last_name: rest.join(" "),
    },
  };
}
