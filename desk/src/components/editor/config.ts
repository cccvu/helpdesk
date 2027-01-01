import {
  RichTextKit,
  Paragraph,
  HeadingGroup,
  Separator,
  Bold,
  Italic,
  Strike,
  FontColor,
  FontHighlight,
  AlignLeft,
  AlignCenter,
  AlignRight,
  BulletList,
  OrderedList,
  Blockquote,
  InlineCode,
  InsertLink,
  InsertImage,
  InsertVideo,
  InsertTable,
  HorizontalRule,
  commentToolbar,
  Iframe,
  type MenuItem,
  type CommandMenuItem,
  type RichTextKitOptions,
} from "frappe-ui/editor";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import type { MaybeRefOrGetter } from "vue";
import { CleanStyles, ComponentUtils, HandleExcelPaste } from "@/tiptap-extensions";
import {
  allowlistHosts,
  isAllowedIframeSrc,
  YOUTUBE_EMBEDS,
} from "./iframeAllowlist.js";

/** A mentionable agent as the new editor expects it: `{ id, label }`. */
export interface MentionItem {
  id: string;
  label: string;
}

/** Kit members an editor may switch off (`false`), e.g. media it can't upload. */
export type EditorKitOptions = Pick<Partial<RichTextKitOptions>, "image" | "video">;

/**
 * Iframe node that keeps only sources under `srcPrefixes`. frappe-ui's own
 * allowlist is host-only, and embeds outside the page's frame-src render blank.
 * Built on first use: a top-level call here would pull the editor into the
 * chunk every page loads.
 */
let prefixedIframe: ReturnType<typeof definePrefixedIframe> | undefined;

function definePrefixedIframe() {
  return Iframe.extend<{
    allowlist?: readonly string[];
    HTMLAttributes: Record<string, unknown>;
    srcPrefixes: readonly string[];
  }>({
    addOptions() {
      return {
        HTMLAttributes: {},
        ...this.parent?.(),
        srcPrefixes: YOUTUBE_EMBEDS,
      };
    },

    parseHTML() {
      const prefixes = this.options.srcPrefixes;
      // Check the raw attribute: the node's `src` attribute parser stores it as-is.
      return (this.parent?.() ?? []).map((rule) => ({
        ...rule,
        getAttrs: (element: HTMLElement) => {
          if (!isAllowedIframeSrc(element.getAttribute("src"), prefixes)) {
            return false;
          }
          return rule.getAttrs ? rule.getAttrs(element) : rule.attrs ?? null;
        },
      }));
    },

    addProseMirrorPlugins() {
      const prefixes = this.options.srcPrefixes;
      const name = this.name;
      // Commands and JSON content skip parseHTML, so drop what they let in.
      const guard = new Plugin({
        key: new PluginKey("iframeSrcPrefixes"),
        appendTransaction(transactions, _oldState, state) {
          if (!transactions.some((tr) => tr.docChanged)) return null;
          const rejected: number[] = [];
          state.doc.descendants((node, pos) => {
            if (node.type.name === name) {
              if (!isAllowedIframeSrc(node.attrs.src, prefixes)) rejected.push(pos);
              return false;
            }
            return !node.isTextblock;
          });
          if (!rejected.length) return null;
          const tr = state.tr;
          for (const pos of rejected.reverse()) {
            const node = tr.doc.nodeAt(pos);
            if (node) tr.delete(pos, pos + node.nodeSize);
          }
          return tr;
        },
      });
      return [...(this.parent?.() ?? []), guard];
    },
  });
}

/**
 * Build the extension list for a Helpdesk rich-text editor.
 *
 * Mentions are passed as a reactive getter so the `@` list stays in sync as
 * agents load (the v0 `:mentions` snapshot prop is what broke suggestions).
 * `iframeAllowlist` holds URL prefixes (default: YouTube's embed player).
 */
export function buildEditorExtensions(options: {
  mentions?: MaybeRefOrGetter<MentionItem[]>;
  extra?: unknown[];
  iframeAllowlist?: readonly string[] | undefined;
  kit?: EditorKitOptions | undefined;
} = {}) {
  const srcPrefixes = options.iframeAllowlist ?? YOUTUBE_EMBEDS;
  const kit = RichTextKit.configure({
    heading: { levels: [2, 3, 4, 5, 6] },
    ...options.kit,
    iframe: false,
    ...(options.mentions ? { mention: { items: options.mentions } } : {}),
  });
  return [
    kit,
    (prefixedIframe ??= definePrefixedIframe()).configure({
      allowlist: allowlistHosts(srcPrefixes),
      srcPrefixes,
    }),
    ComponentUtils,
    HandleExcelPaste,
    CleanStyles,
    ...(options.extra ?? []),
  ];
}

/** Clear-formatting toolbar button (ports the v0 `ClearFormattingUtility`). */
export const ClearFormatting: CommandMenuItem = {
  label: "Clear formatting",
  icon: "lucide-brush-cleaning",
  action: (editor) =>
    editor.chain().focus().unsetAllMarks().clearNodes().cleanStyles().run(),
};

/** Full toolbar mirroring the v0 `textEditorMenuButtons`. */
export const fullToolbar: MenuItem[] = [
  HeadingGroup,
  Separator,
  Bold,
  Italic,
  Strike,
  FontColor,
  FontHighlight,
  Separator,
  AlignLeft,
  AlignCenter,
  AlignRight,
  Separator,
  BulletList,
  OrderedList,
  Blockquote,
  InlineCode,
  Separator,
  InsertLink,
  InsertImage,
  InsertVideo,
  InsertTable,
  HorizontalRule,
  Separator,
  ClearFormatting,
];

/**
 * Curated toolbar for the new-ticket / base editor (ports the v0 `fixedMenu`).
 * Kept compact so the toolbar + Discard/Submit fit on one row.
 */
export const ticketToolbar: MenuItem[] = [
  Paragraph,
  HeadingGroup,
  Separator,
  Bold,
  Italic,
  Separator,
  BulletList,
  OrderedList,
  Separator,
  InsertImage,
  InsertVideo,
  InsertLink,
  Blockquote,
  InlineCode,
  ClearFormatting,
];

/** Compact bubble/inline toolbar for comment display + inline editing. */
export { commentToolbar };
