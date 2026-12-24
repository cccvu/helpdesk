/**
 * Mirrors HD Saved Reply has_permission: only the owner or a manager may change or delete.
 * No owner yet means a reply being created, which is the session user's.
 * @param {string | undefined} owner
 * @param {{ userId?: string, isAdmin?: boolean, isManager?: boolean }} user
 * @returns {boolean}
 */
export function canEditSavedReply(owner, user) {
  return Boolean(
    !owner ||
      user.isAdmin ||
      user.isManager ||
      owner.toLowerCase() === user.userId?.toLowerCase()
  );
}
