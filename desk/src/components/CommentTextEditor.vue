<template>
  <Editor
    ref="editorRef"
    v-model="newComment"
    :extensions="extensions"
    :editable="editable && !submitting"
    :placeholder="placeholder"
    :upload-function="(file:any)=>uploadFunction(file, doctype, ticketId)"
  >
    <template #default="{ isEmpty }">
      <EditorContent
        :class="[
          'prose-sm max-w-none',
          editable &&
            'min-h-[7rem] mx-5 max-h-[44vh] overflow-y-auto border-t py-3',
          getFontFamily(newComment),
        ]"
      />
      <!-- Attachments -->
      <AttachmentList
        class="my-2 ms-5"
        :attachments="attachments"
        @remove="removeAttachment"
      />
      <div v-if="editable" class="flex flex-col gap-2 border-t">
        <div class="px-4">
          <!-- Fixed Menu -->
          <div class="flex justify-between overflow-hidden py-2.5">
            <div class="flex items-center overflow-x-auto w-[60%]">
              <div class="inline-flex items-center gap-1.5 p-1">
                <FileUploader
                  :upload-args="{
                    doctype: doctype,
                    docname: ticketId,
                    private: true,
                  }"
                  @success="(f) => attachments.push(f)"
                >
                  <template #default="{ openFileSelector, uploading }">
                    {{ void (loading = uploading) }}
                    <button
                      class="flex rounded p-1 text-ink-gray-8 transition-colors focus-within:ring-0 hover:bg-surface-gray-2"
                      @click="openFileSelector()"
                      :disabled="uploading"
                    >
                      <LoadingIndicator v-if="uploading" class="h-4 w-4" />
                      <AttachmentIcon
                        v-else
                        class="h-4 w-4"
                        style="stroke-width: 1.5 !important"
                      />
                    </button>
                  </template>
                </FileUploader>
                <div class="h-4 w-[2px] border-s ms-1" />
              </div>
              <EditorFixedMenu :items="fullToolbar" />
            </div>
            <div class="flex items-center justify-end gap-x-2 w-[40%]">
              <Button
                label="Discard"
                @click="
                  () => {
                    newComment = '';
                    attachments = [];
                    emit('discard');
                  }
                "
              />
              <Button
                variant="solid"
                :label="label"
                :disabled="isDisabled"
                :loading="loading || submitting"
                @click="submitComment()"
              />
            </div>
          </div>
        </div>
      </div>
    </template>
  </Editor>
</template>
<script setup lang="ts">
import {
  FileUploader,
  LoadingIndicator,
  createResource,
  toast,
} from "frappe-ui";
import { Editor, EditorContent, EditorFixedMenu } from "frappe-ui/editor";
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";

import { AttachmentList } from "@/components/";
import { buildEditorExtensions, fullToolbar } from "@/components/editor/config";
import { AttachmentIcon } from "@/components/icons/";
import { useOnboardingStep } from "@/composables/onboarding";
import { useTyping } from "@/composables/realtime";
import { userKey, userStorage } from "@/composables/userStorage";
import { useAgentStore } from "@/stores/agent";
import {
  getFontFamily,
  isContentEmpty,
  removeAttachmentFromServer,
  uploadFunction,
} from "@/utils";
import { storeToRefs } from "pinia";

const updateOnboardingStep = useOnboardingStep();
const { agents: agentsList, dropdown } = storeToRefs(useAgentStore());

const props = defineProps({
  ticketId: {
    type: String,
    default: null,
  },
  placeholder: {
    type: String,
    default: null,
  },
  label: {
    type: String,
    default: "Comment",
  },
  editable: {
    type: Boolean,
    default: true,
  },
  doctype: {
    type: String,
    default: "HD Ticket",
  },
});

const emit = defineEmits(["submit", "discard"]);

const draftKey = "commentBoxContent" + props.ticketId;
const newComment = userStorage(draftKey, null);

// Mentions as a reactive getter so the `@` list stays in sync as agents load.
const extensions = buildEditorExtensions({
  mentions: () =>
    (dropdown.value ?? []).map((a: { label: string; value: string }) => ({
      id: a.value,
      label: a.label,
    })),
});

// Initialize typing composable
const { onUserType, cleanup } = useTyping(props.ticketId);

const attachments = ref([]);
const isDisabled = computed(() => {
  return isContentEmpty(newComment.value) || loading.value || submitting.value;
});
const loading = ref(false);
// Not `loading`: the FileUploader slot above overwrites that on every render.
const submitting = ref(false);

function removeAttachment(attachment) {
  attachments.value = attachments.value.filter((a) => a !== attachment);
  removeAttachmentFromServer(attachment.name);
}

// True once the server saved the comment; false if nothing was sent or it was refused.
async function submitComment(): Promise<boolean> {
  if (submitting.value || isContentEmpty(newComment.value)) {
    return false;
  }
  submitting.value = true;
  const comment = createResource({
    url: "run_doc_method",
    makeParams: () => ({
      dt: props.doctype,
      dn: props.ticketId,
      method: "new_comment",
      args: {
        content: newComment.value,
        attachments: attachments.value,
      },
    }),
    onSuccess: () => {
      submitting.value = false;
      updateOnboardingStep("comment_on_ticket");
      emit("submit");
      attachments.value = [];
      newComment.value = null;
      // Unmounted before the reply, the storage watcher is gone: drop the sent draft too.
      localStorage.removeItem(userKey(draftKey));
    },
    onError: (error) => {
      submitting.value = false;
      // Keep the text so it can be fixed and sent again.
      toast.error(error?.messages?.[0] || error?.message);
      // The read-only lock dropped focus to the page: put it back once editable.
      nextTick(() => editor.value?.commands.focus("end"));
    },
  });

  try {
    await comment.submit();
    return true;
  } catch {
    // onError has shown the refusal; submit() rethrows it.
    return false;
  }
}

const editorRef = ref(null);
const editor = computed(() => editorRef.value?.editor);

// Watch for changes in comment content to trigger typing events
watch(newComment, (newValue, oldValue) => {
  if (newValue !== oldValue && newValue) {
    onUserType();
  }
});

onMounted(() => {
  if (
    agentsList.value.loading ||
    agentsList.value.data?.length ||
    agentsList.value.list.promise
  ) {
    return;
  }
  agentsList.value.fetch();
});

onBeforeUnmount(() => {
  cleanup();
  if (isContentEmpty(newComment.value)) {
    localStorage.removeItem(userKey(draftKey));
  }
});

defineExpose({
  submitComment,
  editor,
});
</script>
