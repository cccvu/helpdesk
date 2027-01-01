import { Extension, type RawCommands } from "@tiptap/core";
import { Fragment, Slice, type Node as PMNode } from "@tiptap/pm/model";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { toast } from "frappe-ui";
import {
  Image,
  ImageGroup,
  ImageViewer,
  InsertImage,
  InsertVideo,
  Video,
  type MenuItem,
} from "frappe-ui/editor";
import {
  fullToolbar,
  type EditorKitOptions,
} from "@/components/editor/config";
import { FieldAutocomplete } from "@/tiptap-extensions";
import { __ } from "@/translation";
import { clipboardCarriesMedia } from "./clipboardMedia.js";

const MEDIA_NODES = new Set(["image", "video", "imageGroup"]);

function withoutCommands(
  commands: Partial<RawCommands> | undefined,
  names: readonly string[]
): Partial<RawCommands> {
  return Object.fromEntries(
    Object.entries(commands ?? {}).filter(([name]) => !names.includes(name))
  ) as Partial<RawCommands>;
}

// Without the upload commands frappe-ui hides /image and /video and file drops
// insert nothing; Replace and Retry on stored media become no-ops.
const SavedReplyImage = Image.extend({
  addCommands() {
    return {
      ...withoutCommands(this.parent?.(), [
        "uploadImage",
        "selectAndUploadImage",
      ]),
      replaceImage: () => () => false,
      reuploadImage: () => () => false,
    };
  },
  addInputRules() {
    return [];
  },
});

const SavedReplyVideo = Video.extend({
  addCommands() {
    return {
      ...withoutCommands(this.parent?.(), [
        "uploadVideo",
        "uploadVideoFiles",
        "selectAndUploadVideo",
      ]),
      replaceVideo: () => () => false,
      reuploadVideo: () => () => false,
    };
  },
  addInputRules() {
    return [];
  },
});

function withoutMedia(fragment: Fragment): Fragment {
  let changed = false;
  const kept: PMNode[] = [];
  fragment.forEach((child) => {
    if (MEDIA_NODES.has(child.type.name)) {
      changed = true;
      return;
    }
    const content = withoutMedia(child.content);
    if (content === child.content) {
      kept.push(child);
      return;
    }
    changed = true;
    const copy = child.type.validContent(content)
      ? child.copy(content)
      : child.type.createAndFill(child.attrs, content, child.marks);
    if (copy) kept.push(copy);
  });
  return changed ? Fragment.fromArray(kept) : fragment;
}

// How deep a slice can stay open along its first or last edge.
function openDepth(fragment: Fragment, wanted: number, start: boolean): number {
  let depth = 0;
  let node = start ? fragment.firstChild : fragment.lastChild;
  while (depth < wanted && node && !node.isLeaf) {
    depth += 1;
    node = start ? node.firstChild : node.lastChild;
  }
  return depth;
}

function sliceWithoutMedia(slice: Slice): Slice {
  const content = withoutMedia(slice.content);
  if (content === slice.content) return slice;
  return new Slice(
    content,
    openDepth(content, slice.openStart, true),
    openDepth(content, slice.openEnd, false)
  );
}

function warnNoMedia() {
  toast.warning(__("Images and videos can't be added to a saved reply."));
}

function fileTypes(data: DataTransfer): string[] {
  return Array.from(data.files ?? [], (file) => file.type);
}

// Above Link's 1000, so it runs before every frappe-ui paste handler that
// would upload or insert media.
const NoMediaPaste = Extension.create({
  name: "savedReplyNoMediaPaste",
  priority: 1100,
  addProseMirrorPlugins() {
    return [
      new Plugin({
        key: new PluginKey("savedReplyNoMediaPaste"),
        props: {
          // Also runs for drops; moving media already in the reply is fine.
          transformPasted: (slice, view) =>
            view.dragging ? slice : sliceWithoutMedia(slice),
          // Excel's cell picture is let through to HandleExcelPaste, which
          // inserts no media; safe only while this editor has no upload function.
          handlePaste: (view, event, slice) => {
            const data = event.clipboardData;
            if (!data) return false;
            const carriesMedia = clipboardCarriesMedia(
              data.getData("text/html"),
              data.getData("text/plain"),
              fileTypes(data),
              Array.from(data.types ?? [])
            );
            if (!carriesMedia) return false;
            event.preventDefault();
            if (slice.size) {
              view.dispatch(
                view.state.tr
                  .replaceSelection(slice)
                  .scrollIntoView()
                  .setMeta("paste", true)
                  .setMeta("uiEvent", "paste")
              );
            }
            warnNoMedia();
            return true;
          },
          handleDOMEvents: {
            // frappe-ui's MediaDrop swallows media files silently; say why.
            drop: (view, event) => {
              const data = event.dataTransfer;
              if (view.dragging || !data) return false;
              const carriesMedia = clipboardCarriesMedia(
                data.getData("text/html"),
                data.getData("text/plain"),
                fileTypes(data)
              );
              if (carriesMedia) warnNoMedia();
              return false;
            },
          },
        },
      }),
    ];
  },
});

/**
 * The saved-reply editor's kit, extensions and toolbar, passed together. Its
 * mail can't show recipients the private files media uploads as, so it inserts
 * none; stored media still loads and saves.
 */
export const savedReplyEditor: {
  kit: EditorKitOptions;
  extensions: unknown[];
  toolbar: MenuItem[];
} = {
  kit: { image: false, video: false },
  extensions: [
    SavedReplyImage,
    ImageGroup,
    ImageViewer,
    SavedReplyVideo,
    NoMediaPaste,
    FieldAutocomplete,
  ],
  toolbar: fullToolbar.filter(
    (item) => item !== InsertImage && item !== InsertVideo
  ),
};
