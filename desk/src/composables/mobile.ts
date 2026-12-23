import { ref } from "vue";

export const mobileSidebarOpened = ref(false);
// The button that opened the drawer. Safari doesn't focus a tapped button, so
// document.activeElement can't be used to find it.
export const mobileSidebarOpener = ref<HTMLElement | null>(null);
