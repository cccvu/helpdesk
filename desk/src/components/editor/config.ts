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
import type { Attributes } from "@tiptap/core";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import type { MaybeRefOrGetter } from "vue";
import { CleanStyles, ComponentUtils, HandleExcelPaste } from "@/tiptap-extensions";
import {
  allowlistHosts,
  canonicalIframeSrc,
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
 * Iframe node that keeps only sources under `srcPrefixes` (none by default).
 * frappe-ui's own allowlist is host-only, and embeds outside the page's
 * frame-src render blank.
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
        srcPrefixes: [],
      };
    },

    addAttributes() {
      const parent = (this.parent?.() ?? {}) as Attributes;
      const prefixes = this.options.srcPrefixes;
      // Tiptap's attribute parsers win over the rule's getAttrs: store the src here.
      return {
        ...parent,
        src: {
          ...parent.src,
          parseHTML: (element: HTMLElement) =>
            canonicalIframeSrc(element.getAttribute("src"), prefixes),
        },
      };
    },

    parseHTML() {
      const prefixes = this.options.srcPrefixes;
      return (this.parent?.() ?? []).map((rule) => ({
        ...rule,
        getAttrs: (element: HTMLElement) => {
          if (!canonicalIframeSrc(element.getAttribute("src"), prefixes)) {
            return false;
          }
          return rule.getAttrs ? rule.getAttrs(element) : rule.attrs ?? null;
        },
      }));
    },

    addProseMirrorPlugins() {
      const prefixes = this.options.srcPrefixes;
      const name = this.name;
      // Commands and JSON content skip parseHTML; frappe-ui checks only the
      // host, so move its aliases to the allowed form and drop the rest.
      const guard = new Plugin({
        key: new PluginKey("iframeSrcPrefixes"),
        appendTransaction(transactions, _oldState, state) {
          if (!transactions.some((tr) => tr.docChanged)) return null;
          const fixes: { pos: number; src: string | null }[] = [];
          state.doc.descendants((node, pos) => {
            if (node.type.name === name) {
              if (!isAllowedIframeSrc(node.attrs.src, prefixes)) {
                const src = canonicalIframeSrc(node.attrs.src, prefixes);
                fixes.push({ pos, src });
              }
              return false;
            }
            return !node.isTextblock;
          });
          if (!fixes.length) return null;
          const tr = state.tr;
          for (const { pos, src } of fixes.reverse()) {
            const node = tr.doc.nodeAt(pos);
            if (!node) continue;
            if (src) tr.setNodeMarkup(pos, undefined, { ...node.attrs, src });
            else tr.delete(pos, pos + node.nodeSize);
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
