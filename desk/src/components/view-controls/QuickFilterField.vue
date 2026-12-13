<template>
  <FormControl
    v-if="filter.type == 'Check'"
    :label="filter.label"
    type="checkbox"
    :checked="props.value"
    @change.stop="updateFilter(filter, $event.target.checked)"
    class="w-36"
  />
  <FormControl
    v-else-if="filter.type === 'Select'"
    class="form-control cursor-pointer [&_select]:cursor-pointer w-36"
    type="select"
    :model-value="props.value || undefined"
    :options="selectOptions"
    :placeholder="filter.label"
    @update:modelValue="(v) => updateFilter(filter, v || '')"
  />
  <Link
    v-else-if="filter.type === 'Link'"
    :value="props.value"
    :doctype="filter.options"
    :placeholder="filter.label"
    @change="(data) => updateFilter(filter, data)"
    class="w-36"
  />
  <component
    v-else-if="['Date', 'Datetime'].includes(filter.type)"
    class="border-none w-36"
    :is="filter.type === 'Date' ? DatePicker : DateTimePicker"
    :value="props.value"
    @change="(v) => updateFilter(filter, v)"
    :placeholder="filter.label"
  />
  <TextInput
    v-else
    :value="props.value"
    type="text"
    :placeholder="filter.label"
    @input.stop="debouncedFn(filter, $event.target.value)"
  />
</template>
<script setup>
import { Link } from "@/components";
import { useDebounceFn } from "@vueuse/core";
import { DatePicker, DateTimePicker, FormControl, TextInput } from "frappe-ui";
import { computed, inject } from "vue";
import { formatFilterValueKey } from "./filter/filter";

const props = defineProps({
  filter: {
    type: Object,
    required: true,
  },
  value: {
    type: [String, Boolean],
    required: true,
  },
});

const emit = defineEmits(["applyQuickFilter"]);

const formatFilterValue = inject(formatFilterValueKey, undefined);

// Select values are labelled like the filter popover does; the empty
// "no filter" option keeps its blank label.
const selectOptions = computed(() => {
  const options = props.filter.options;
  if (!formatFilterValue || !Array.isArray(options)) return options;
  return options.map((option) => {
    const value = typeof option === "string" ? option : option?.value;
    if (!value) return option;
    return { label: formatFilterValue(props.filter.name, value), value };
  });
});

const debouncedFn = useDebounceFn((f, value) => {
  emit("applyQuickFilter", f, value);
}, 500);

function updateFilter(f, value) {
  emit("applyQuickFilter", f, value);
}
</script>
