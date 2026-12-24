import { useAuthStore } from "@/stores/auth";
import { canEditSavedReply } from "./canEditSavedReply.js";

export function useCanEditSavedReply() {
  const authStore = useAuthStore();
  return (owner?: string) => canEditSavedReply(owner, authStore);
}
