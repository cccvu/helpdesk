import { Extension, type RawCommands } from "@tiptap/core";
import { Fragment, Slice, type Node as PMNode } from "@tiptap/pm/model";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Image, ImageGroup, ImageViewer, Video } from "frappe-ui/editor";
import type { EditorKitOptions } from "@/components/editor/config";
import { clipboardCarriesMedia } from "./clipboardMedia.js";

// A saved reply's mail can't show recipients the private files media uploads
// as, so its editor inserts none. Stored media still loads and saves.
export const savedReplyKit: EditorKitOptions = { image: false, video: false };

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
          handlePaste: (view, event, slice) => {
            const data = event.clipboardData;
            if (!data) return false;
            const fileTypes = Array.from(data.files ?? [], (file) => file.type);
            const carriesMedia = clipboardCarriesMedia(
              data.getData("text/html"),
              data.getData("text/plain"),
              fileTypes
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
            return true;
          },
        },
      }),
    ];
  },
});

/** Extensions for a saved-reply editor built with `kit: savedReplyKit`. */
export const savedReplyExtensions = [
  SavedReplyImage,
  ImageGroup,
  ImageViewer,
  SavedReplyVideo,
  NoMediaPaste,
];
