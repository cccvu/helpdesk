<template>
  <div>
    <LayoutHeader>
      <template #left-header>
        <ViewBreadcrumbs
          :label="__('Tickets')"
          :route-name="isCustomerPortal ? 'TicketsCustomer' : 'TicketsAgent'"
          :options="dropdownOptions"
          :dropdown-actions="(view) => viewActions(view, viewDialogConfig)"
          :current-view="currentView"
        />
      </template>
      <template #right-header>
        <Button
          class="rtl:flex-row-reverse"
          :label="__('Create')"
          theme="gray"
          variant="solid"
          :route="{ name: isCustomerPortal ? 'TicketNew' : 'TicketAgentNew' }"
        >
          <template #prefix>
            <LucidePlus class="h-4 w-4" />
          </template>
        </Button>
      </template>
    </LayoutHeader>
    <ListViewBuilder ref="listViewRef" :options="options" />
    <ExportModal
      v-model="showExportModal"
      :rowCount="$refs.listViewRef?.list?.data?.total_count ?? 0"
      @update="
        ({ export_type, export_all }) => exportRows(export_type, export_all)
      "
    />
    <ViewModal
      v-if="viewDialogConfig.show"
      v-model="viewDialogConfig"
      @update="onViewModalUpdate"
    />
    <BulkReplyModal
      v-if="bulkReplyOpened"
      v-model="showBulkReplyModal"
      :selections="listSelections"
      @success="listViewRef?.unselectAll()"
    />
    <BulkEditModal
      v-if="bulkEditOpened"
      v-model="showBulkEditModal"
      :selections="listSelections"
      @success="reset(true)"
    />
    <BulkAssignModal
      v-model="showBulkAssignModal"
      :selections="listSelections"
      @success="reset(true)"
    />
  </div>
</template>

<script setup lang="ts">
import { LayoutHeader, ListViewBuilder } from "@/components";
import { TicketIcon } from "@/components/icons";
import IndicatorIcon from "@/components/icons/IndicatorIcon.vue";
import TicketPriority from "@/components/TicketPriority.vue";
import BulkAssignModal from "@/components/ticket-agent/BulkAssignModal.vue";
import ExportModal from "@/components/ticket/ExportModal.vue";
import { ROW_PEEK_ATTRS } from "@/components/listRowActions.js";
import ViewBreadcrumbs from "@/components/ViewBreadcrumbs.vue";
import { normalizeFilters } from "@/components/view-controls/filter";
import { resolveAtMe } from "@/components/view-controls/filter/assignee.js";
import ViewModal from "@/components/ViewModal.vue";
import { currentView, useView } from "@/composables/useView";
import { useAuthStore } from "@/stores/auth";
import { globalStore } from "@/stores/globalStore";
import { useTicketStatusStore } from "@/stores/ticketStatus";
import { portalFilterLabel } from "@/stores/ticketStatusLookup.js";
import { __ } from "@/translation";
import { View } from "@/types";
import { isCustomerPortal, shortDuration } from "@/utils";
import { Badge, dayjsLocal, Tooltip, usePageMeta } from "frappe-ui";
import {
  computed,
  defineAsyncComponent,
  h,
  mergeProps,
  onMounted,
  onUnmounted,
  reactive,
  ref,
} from "vue";
import { useRoute, useRouter } from "vue-router";

const router = useRouter();
const route = useRoute();

const {
  getCurrentUserViews,
  publicViews,
  pinnedViews,
  findView,
  standardViews,
  viewActions,
  handleView,
  resetViewDialog,
} = useView("HD Ticket");

const activeView = computed(() => findView(route.query.view as string).value);
const hasActiveFilters = computed(
  () => Object.keys(listViewRef.value?.list?.params?.filters || {}).length > 0
);

const { $socket } = globalStore();
const { isManager, userId } = useAuthStore();

const listViewRef = ref(null);
const showExportModal = ref(false);

const statusStore = useTicketStatusStore();
const { getStatus } = statusStore;

const listSelections = ref(new Set());

const showBulkReplyModal = ref(false);
const showBulkEditModal = ref(false);
const showBulkAssignModal = ref(false);

// The reply dialog pulls in the editor and the edit dialog the field inputs,
// so each loads on first open. Once mounted they stay mounted: the reply
// draft survives a close, and the edit dialog keeps its progress listener.
const BulkReplyModal = defineAsyncComponent(
  () => import("@/components/ticket-agent/BulkReplyModal.vue")
);
const BulkEditModal = defineAsyncComponent(
  () => import("@/components/ticket-agent/BulkEditModal.vue")
);
const bulkReplyOpened = ref(false);
const bulkEditOpened = ref(false);

// Replying, assigning and editing in bulk are agent-side actions only.
const agentOnly = () => !isCustomerPortal.value;

const selectBannerActions = [
  {
    label: __("Reply"),
    icon: "lucide-corner-up-left",
    inline: true,
    condition: agentOnly,
    onClick: (selections: Set<string>) => {
      listSelections.value = new Set(selections);
      bulkReplyOpened.value = true;
      showBulkReplyModal.value = true;
    },
  },
  {
    label: __("Assign"),
    icon: "lucide-user-plus",
    inline: true,
    condition: agentOnly,
    onClick: (selections: Set<string>) => {
      listSelections.value = new Set(selections);
      showBulkAssignModal.value = true;
    },
  },
  {
    label: __("Export"),
    icon: "lucide-download",
    onClick: (selections: Set<string>) => {
      listSelections.value = new Set(selections);
      showExportModal.value = true;
    },
  },
  {
    label: __("Edit"),
    icon: "lucide-pencil",
    condition: agentOnly,
    onClick: (selections: Set<string>) => {
      listSelections.value = new Set(selections);
      bulkEditOpened.value = true;
      showBulkEditModal.value = true;
    },
  },
];

const options = computed(() => ({
  doctype: "HD Ticket",
  title: __("Tickets"),
  titleField: "subject",
  // Filters store the status name; the portal shows its customer label.
  formatFilterValue: isCustomerPortal.value
    ? (field: string, value: any) =>
        portalFilterLabel(statusStore.statuses.data, field, value)
    : undefined,
  columnConfig: {
    subject: {
      custom: ({ row, item }) => {
        const seenBy = row._seen ? JSON.parse(row._seen) : [];
        const isSeen = seenBy.includes(userId || "");
        return h(
          "span",
          {
            class: ["truncate flex-1", !isSeen && "font-semibold"],
          },
          [
            item,
            // The bold weight isn't announced; this ends up in the row
            // link's accessible name ("Subject, Unread").
            !isSeen && h("span", { class: "sr-only" }, `, ${__("Unread")}`),
          ]
        );
      },
    },
    status: {
      custom: ({ item }) => {
        const status = getStatus(item);
        const label = isCustomerPortal.value
          ? status?.["label_customer"]
          : status?.["label_agent"];
        // Hugs its content, so the filter button's hover pill covers the
        // value only, not the blank rest of the cell.
        return h(
          "div",
          { class: "flex min-w-0 items-center gap-1.5 justify-start" },
          [
            h(IndicatorIcon, { class: status?.["parsed_color"] }),
            h("span", { class: "truncate text-base" }, label),
          ]
        );
      },
    },
    priority: {
      custom: ({ item }) => h(TicketPriority, { priority: item }),
    },
    agreement_status: {
      custom: ({ item }) => {
        if (!item) return null;
        return h(Badge, {
          label: __(item),
          theme: slaStatusColorMap[item],
          variant: "subtle",
        });
      },
    },
    response_by: {
      custom: ({ row, item }) => handleResponseByField(row, item),
    },
    resolution_by: {
      custom: ({ row, item }) => handleResolutionByField(row, item),
    },
  },
  isCustomerPortal: isCustomerPortal.value,
  selectable: true,
  showSelectBanner: true,
  selectBannerActions,
  emptyState: {
    title: __("No tickets found"),
    icon: h(TicketIcon, {
      class: "h-10 w-10",
    }),
    description:
      activeView.value?.public || activeView.value?.pinned
        ? __(
            "No tickets found for this view. Try adjusting your filters or creating a new view."
          )
        : hasActiveFilters.value
        ? __(
            "No tickets found for the applied filters. Try adjusting or clearing your filters."
          )
        : undefined,
  },
  // Agents only: the portal isn't told about new tickets.
  newRowsLabel: isCustomerPortal.value
    ? undefined
    : (n: number | null) =>
        n == null
          ? __("New tickets")
          : n === 1
          ? __("1 new ticket")
          : __("{0} new tickets", [n]),
  rowRoute: {
    name: isCustomerPortal.value ? "TicketCustomer" : "TicketAgent",
    prop: "ticketId",
  },
  hideColumnSetting: false,
}));

function handleResponseByField(row: any, item: string) {
  if (!row.sla) return null; // nothing promised, so nothing to report against
  if (row.first_responded_on) {
    // no target means it was never breached, so responding at all fulfils it
    const fulfilled =
      !item || dayjsLocal(row.first_responded_on).isBefore(dayjsLocal(item));
    return slaOutcomeBadge(fulfilled);
  }
  if (!item) return null;
  if (dayjsLocal(item).isBefore(dayjsLocal())) return slaOutcomeBadge(false);
  return h(
    Tooltip,
    {
      text: dayjsLocal(item).format("LLLL z"),
    },
    // A peek: above the row link, so the tooltip opens on hover; a click
    // still opens the ticket through the row fallback.
    h(
      "span",
      mergeProps(ROW_PEEK_ATTRS, { class: "inline-flex" }),
      h(Badge, {
        label: shortDuration(item),
        variant: "subtle",
        theme: "orange",
      })
    )
  );
}

function slaOutcomeBadge(fulfilled: boolean) {
  return h(Badge, {
    label: fulfilled ? __("Fulfilled") : __("Failed"),
    theme: fulfilled ? "gray" : "red",
    variant: "subtle",
  });
}

function handleResolutionByField(row: any, item: string) {
  if (!row.sla) return null;
  const status = getStatus(row.status) || {};
  if (status.category === "Paused") {
    return h(Badge, {
      label: __("Paused"),
      theme: "blue",
      variant: "subtle",
    });
  }
  if (row.resolution_date) {
    const fulfilled =
      !item || dayjsLocal(row.resolution_date).isBefore(dayjsLocal(item));
    return slaOutcomeBadge(fulfilled);
  }
  if (!item) return null;
  // In progress but the resolution deadline has already passed.
  if (dayjsLocal(item).isBefore(dayjsLocal())) return slaOutcomeBadge(false);
  // In progress with a future deadline: show the live countdown.
  return h(
    Tooltip,
    {
      text: dayjsLocal(item).format("LLLL z"),
    },
    // A peek: above the row link, so the tooltip opens on hover; a click
    // still opens the ticket through the row fallback.
    h(
      "span",
      mergeProps(ROW_PEEK_ATTRS, { class: "inline-flex" }),
      h(Badge, {
        label: shortDuration(item),
        variant: "subtle",
        theme: "violet",
      })
    )
  );
}

async function exportRows(
  export_type: "CSV" | "Excel" = "Excel",
  export_all: boolean = false
) {
  const list = listViewRef.value?.list;
  if (!list) return;

  const fields = JSON.stringify(list.data.columns.map((f) => f.key));
  const order_by = list.params.order_by;

  // export_query skips the list API's `@me` resolution and exact assignee
  // match, so there `_` in an assignee filter is a LIKE wildcard (issue 184)
  const conditions = normalizeFilters(list.params.filters).map(
    ([field, operator, value]) => [
      field,
      operator,
      resolveAtMe(field, value, userId),
    ]
  );
  let pageLength: number;

  if (export_all) {
    pageLength = list.data.total_count;
  } else {
    pageLength = listSelections.value.size;
    conditions.push(["name", "in", Array.from(listSelections.value)]);
  }
  const filters = JSON.stringify(conditions);

  window.location.href = `/api/method/frappe.desk.reportview.export_query?file_format_type=${export_type}&title=HD Ticket&doctype=HD Ticket&fields=${fields}&filters=${encodeURIComponent(
    filters
  )}&order_by=${order_by}&page_length=${pageLength}&start=0&view=Report&with_comment_count=1`;
  reset();
  showExportModal.value = false;
}

function reset(reload = false) {
  listViewRef.value?.unselectAll();
  listSelections.value?.clear();
  if (reload) listViewRef.value.reload();
}

const slaStatusColorMap = {
  Fulfilled: "gray",
  Failed: "red",
  "Resolution Due": "orange",
  "First Response Due": "orange",
  Paused: "blue",
};

let viewDialogConfig = reactive({
  show: false,
  view: {
    label: "",
    icon: "",
    name: "",
  },
  mode: "create",
});

const dropdownOptions = computed(() => {
  const items = [
    {
      group: __("Default Views"),
      items: [
        {
          label: __("List View"),
          icon: "lucide-align-justify",
          onClick: () =>
            router.push({
              name: isCustomerPortal.value ? "TicketsCustomer" : "TicketsAgent",
            }),
        },
      ],
    },
  ];

  // Saved Views
  if (getCurrentUserViews.value?.length !== 0) {
    items.push({
      group: __("Saved Views"),
      items: parseViews(getCurrentUserViews.value),
    });
  }
  if (pinnedViews.value?.length !== 0) {
    items.push({
      group: __("Private Views"),
      items: parseViews(pinnedViews.value),
    });
  }

  const allPublicViews = [
    ...(standardViews.value || []),
    ...(publicViews.value || []),
  ];

  const uniquePublicViews = Array.from(
    new Map(allPublicViews.map((v) => [v.name, v])).values()
  );

  items.push({
    group: __("Public Views"),
    items: parseViews(uniquePublicViews),
  });

  items.push({
    group: __("Create View"),
    hideLabel: true,
    items: [
      {
        label: __("Create View"),
        icon: "lucide-plus",
        onClick: () => {
          resetViewDialog(viewDialogConfig);
          viewDialogConfig.show = true;
        },
      },
    ],
  });

  return items;
});

function parseViews(views: View[]) {
  return views?.map((view) => {
    return {
      ...view,
      onClick: () => {
        currentView.value = {
          label: view.label,
          icon: view.icon,
        };
        router.push({
          name: view.route_name,
          query: {
            view: view.name,
          },
        });
      },
    };
  });
}

function onViewModalUpdate(viewInfo: any, action: string) {
  handleView(viewInfo, action, viewDialogConfig, () => listViewRef.value?.list);
}

// Named, so `off` removes only this page's listener (issue 173).
function onNewTicket() {
  listViewRef.value?.offerReload();
}
// Tickets created while the socket was down sent no event.
function onReconnect() {
  listViewRef.value?.offerReload({ unknown: true });
}

onMounted(() => {
  if (!route.query.view) {
    currentView.value = {
      label: __("List"),
      icon: LucideAlignJustify,
    };
  }
  if (!isCustomerPortal.value) {
    $socket.on("helpdesk:new-ticket", onNewTicket);
    $socket.io.on("reconnect", onReconnect);
  }
});

onUnmounted(() => {
  if (!isCustomerPortal.value) {
    $socket.off("helpdesk:new-ticket", onNewTicket);
    $socket.io.off("reconnect", onReconnect);
  }
});

usePageMeta(() => {
  return {
    title: __("Tickets"),
  };
});
</script>
