<template>
  <!--
    Table roles (issue 171): the flat list is one rowgroup; grouped, each group
    is a rowgroup named by its label, and its header is a row of one cell.
    The flat #list-rows has one child per row.
  -->
  <div class="mx-3 h-full overflow-y-auto sm:mx-5" v-if="showGroupedRows">
    <div
      v-for="(group, gi) in groupedRows"
      :key="group.group"
      role="rowgroup"
      :aria-labelledby="group.group.label != '' ? groupLabelId(gi) : undefined"
    >
      <div role="row" :aria-rowindex="groupRowIndex[gi]">
        <div role="cell" :aria-colspan="columnCount">
          <ListGroupHeader :group="group">
            <div
              class="my-2 flex items-center gap-2 text-base-medium text-ink-gray-8 justify-between w-full me-1"
            >
              <div class="flex items-center gap-2 w-full">
                <component v-if="group.icon" :is="group.icon" />
                <div
                  v-if="group.group.label != ''"
                  :id="groupLabelId(gi)"
                  class="flex items-end gap-1 w-full"
                >
                  <span>{{ __(group.group.label) }}</span>
                  <span class="text-xs text-ink-gray-5"
                    >{{
                      group.rows.length +
                      " Article" +
                      (group.rows.length > 1 ? "s" : "")
                    }}
                  </span>
                </div>
              </div>
              <Dropdown
                :options="actions(group)"
                v-if="groupByActions.length > 0"
              >
                <Button variant="ghost" :label="__('More actions')">
                  <template #icon>
                    <IconMoreHorizontal class="h-4 w-4" />
                  </template>
                </Button>
              </Dropdown>
            </div>
          </ListGroupHeader>
        </div>
      </div>
      <ListGroupRows :group="group" data-list-group-rows class="!mt-0">
        <ListViewRow
          v-for="(row, ri) in group.rows"
          :key="row.name"
          v-slot="{ idx, column, item }"
          :row="row"
          :title-label="titleLabel(row)"
          :title-key="titleKey"
          :row-index="groupRowIndex[gi] + 1 + ri"
          class="truncate text-base row"
        >
          <slot v-bind="{ idx, column, item, row }" />
        </ListViewRow>
      </ListGroupRows>
    </div>
  </div>
  <ListRows class="mx-3 sm:mx-5" v-else id="list-rows" role="rowgroup">
    <ListViewRow
      v-for="(row, ri) in groupedRows"
      :key="row.name"
      v-slot="{ idx, column, item }"
      :row="row"
      :title-label="titleLabel(row)"
      :title-key="titleKey"
      :row-index="ri + 2"
      class="truncate text-base"
    >
      <slot v-bind="{ idx, column, item, row }" />
    </ListViewRow>
  </ListRows>
</template>

<script setup>
import {
  Button,
  Dropdown,
  ListGroupHeader,
  ListGroupRows,
  ListRows,
} from "frappe-ui";
import { computed, inject, ref, useId, watch } from "vue";

import IconMoreHorizontal from "~icons/lucide/more-horizontal";
import ListViewRow from "./ListViewRow.vue";
const props = defineProps({
  rows: {
    type: Array,
    required: true,
  },
  groupByActions: {
    type: Array,
    default: () => [],
  },
  /** (row) => string: names the row's checkbox, "Select {title}". */
  titleLabel: {
    type: Function,
    default: (row) => row.name,
  },
  /** The title column's key (ListViewRow's phone layout, issue 174). */
  titleKey: {
    type: String,
    default: "",
  },
});

const groupedRows = ref(props.rows);

// frappe-ui ListView provides it (a computed).
const list = inject("list");
const columnCount = computed(
  () => list.value.columns.length + (list.value.options.selectable ? 1 : 0)
);

const groupIdPrefix = useId();
const groupLabelId = (gi) => `${groupIdPrefix}-group-${gi}`;

/** aria-rowindex of each group's header row: the table header is row 1. */
const groupRowIndex = computed(() => {
  let next = 2;
  return groupedRows.value.map((group) => {
    const index = next;
    next += 1 + (group.rows?.length || 0);
    return index;
  });
});

const actions = (group) => {
  let _actions = props.groupByActions.map((action) => {
    return {
      ...action,
      onClick: () => action.onClick(group),
    };
  });
  if (group.group.label == "General") {
    _actions = _actions.filter((action) => action.label === "Add New Article");
  }
  return _actions;
};

watch(
  () => props.rows,
  (val) => (groupedRows.value = val)
);

let showGroupedRows = computed(() => {
  return props.rows.every(
    (row) => row.group && row.rows && Array.isArray(row.rows)
  );
});
</script>

<style></style>
