import { useAuthStore } from "@/stores/auth";
import { useOnboarding } from "frappe-ui/frappe";

type UpdateOnboardingStep = NonNullable<
  ReturnType<typeof useOnboarding>
>["updateOnboardingStep"];

/** `updateOnboardingStep` for the actions that complete a checklist step. Only
 * managers get the checklist, set up by the desktop sidebar (Sidebar.vue);
 * marking a step before that throws, and must not fail the action it follows. */
export function useOnboardingStep(): (
  ...args: Parameters<UpdateOnboardingStep>
) => void {
  const onboarding = useAuthStore().isManager
    ? useOnboarding("helpdesk")
    : undefined;
  return (...args) => {
    try {
      onboarding?.updateOnboardingStep(...args);
    } catch {
      // Not set up on this layout (phone): the step stays unmarked.
    }
  };
}
