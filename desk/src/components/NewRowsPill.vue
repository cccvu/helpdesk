<template>
  <div class="flex justify-center">
    <Button
      v-if="shown"
      class="min-h-6 min-w-6 rounded-full shadow-md"
      variant="solid"
      size="sm"
      icon-left="lucide-arrow-up"
      :label="text"
      @click="emit('load')"
    />
    <!-- Always mounted: a live region added together with its text isn't announced. -->
    <span class="sr-only" role="status" aria-live="polite" aria-atomic="true">
      {{ announced }}
    </span>
  </div>
</template>

<script setup lang="ts">
import { Button } from "frappe-ui";
import { computed, onBeforeUnmount, ref, watch } from "vue";

// count: null = unknown (e.g. after a socket reconnect); 0 hides the pill (issue 173).
const props = defineProps<{
  count: number | null;
  label: (count: number | null) => string;
}>();
const emit = defineEmits<{ (event: "load"): void }>();

const shown = computed(() => props.count !== 0);
const text = computed(() => props.label(props.count));
const announced = ref("");

// One announcement per burst of events: wait for the text to settle.
let timer: ReturnType<typeof setTimeout> | undefined;
watch(
  [shown, text],
  () => {
    clearTimeout(timer);
    if (!shown.value) {
      announced.value = "";
      return;
    }
    timer = setTimeout(() => (announced.value = text.value), 1500);
  },
  { immediate: true },
);
onBeforeUnmount(() => clearTimeout(timer));
</script>
