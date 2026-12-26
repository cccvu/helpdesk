<template>
  <Layout class="isolate">
    <router-view class="flex flex-1 flex-col overflow-auto" />
  </Layout>
</template>

<script setup lang="ts">
import { useAuthStore } from "@/stores/auth";
import { useTelephonyStore } from "@/stores/telephony";
import { computed, defineAsyncComponent, onBeforeMount, onMounted } from "vue";
import { useRouter } from "vue-router";

import { useScreenSize } from "@/composables/screen";
const router = useRouter();
const authStore = useAuthStore();

const { isMobileView } = useScreenSize();

const MobileLayout = defineAsyncComponent(
  () => import("@/components/layouts/MobileLayout.vue")
);
const DesktopLayout = defineAsyncComponent(
  () => import("@/components/layouts/DesktopLayout.vue")
);

const Layout = computed(() => {
  if (isMobileView.value) {
    return MobileLayout;
  } else {
    return DesktopLayout;
  }
});

onBeforeMount(() => {
  if (!authStore.hasDeskAccess) {
    router.replace({ name: "TicketsCustomer" });
  }
});

// Only the agent UI can place calls; the customer portal never asks.
onMounted(() => {
  if (authStore.hasDeskAccess) useTelephonyStore().fetchCallIntegrationStatus();
});
</script>
