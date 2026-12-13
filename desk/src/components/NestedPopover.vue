<template>
  <Popover v-slot="{ open }">
    <PopoverButton
      ref="reference"
      v-slot="{ open: o }"
      as="template"
      @click="updatePosition"
      @focusin="updatePosition"
      @keydown="updatePosition"
    >
      <slot name="target" :open="o" />
    </PopoverButton>
    <div v-show="open">
      <PopoverPanel
        v-slot="{ open: o, close }"
        ref="popover"
        static
        class="z-[100]"
      >
        <slot name="body" :open="o" :close="close" />
      </PopoverPanel>
    </div>
  </Popover>
</template>

<script setup>
import { nextTick, ref, onBeforeUnmount, watch } from "vue";
import { Popover, PopoverButton, PopoverPanel } from "@headlessui/vue";
import { createPopper } from "@popperjs/core";

const props = defineProps({
  placement: {
    type: String,
    default: "bottom-start",
  },
});

// The target slot renders one element: PopoverButton as="template" puts
// aria-expanded on it, and popper anchors to it (issue 183).
const reference = ref(null);
const popover = ref(null);

let popper = ref(null);

// The slot may swap its element (SortBy does); popper keeps the node it was
// given, so a new anchor needs a new popper (issue 183).
function setupPopper() {
  const anchor = reference.value?.el;
  if (!anchor || !popover.value?.el) return;
  if (popper.value?.state.elements.reference === anchor) {
    popper.value.update();
    return;
  }
  popper.value?.destroy();
  popper.value = createPopper(anchor, popover.value.el, {
    placement: props.placement,
  });
}

function updatePosition() {
  nextTick(() => setupPopper());
}

// A swap while the panel is open re-anchors it at once; the slot renders in
// PopoverButton, so this component's onUpdated never sees it (issue 183).
watch(
  () => reference.value?.el,
  () => popper.value && setupPopper(),
  { flush: "post" }
);

onBeforeUnmount(() => {
  popper.value?.destroy();
});
</script>
