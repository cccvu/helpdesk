<template>
  <div class="flex border-b pe-5 rtl:pe-6">
    <div id="app-header" class="flex-1 w-full"></div>
    <div class="flex items-start justify-center">
      <CallUI v-if="telephonyStore.callingWasEnabled" :userEmail="user" />
    </div>
  </div>
</template>

<script setup>
import { useAuthStore } from "@/stores/auth";
import { useTelephonyStore } from "@/stores/telephony";
import { defineAsyncComponent } from "vue";

// The call UI pulls in the telephony SDKs, so it loads only once calling has
// been enabled.
const CallUI = defineAsyncComponent(() =>
  import("@/components/telephony/CallUI.vue")
);

const { user } = useAuthStore();

const telephonyStore = useTelephonyStore();
</script>
