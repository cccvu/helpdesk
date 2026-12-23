import { useAuthStore } from "@/stores/auth";

/** Mirrors HD Saved Reply has_permission: only the owner or a manager may change or delete. */
export function useCanEditSavedReply() {
  const authStore = useAuthStore();
  // No owner yet means a reply being created, which is the session user's
  return (owner?: string) =>
    !owner ||
    authStore.isAdmin ||
    authStore.isManager ||
    owner.toLowerCase() === authStore.userId?.toLowerCase();
}
