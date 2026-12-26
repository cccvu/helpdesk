import DOMPurify from "dompurify";

// DOMPurify, not an htmlparser2-based sanitizer: it checks the browser's own
// parse, so it can't disagree with how the page renders. The portal sanitizes
// a message with sanitizePortalMessage first, then with sanitizeEmailHtml.

// Email HTML is untrusted. A private instance keeps these settings and hooks
// apart from any other user of DOMPurify on the page.
const purify = DOMPurify(window);

// Page HTML gets its own instance, so its link hook never reaches email.
const pagePurify = DOMPurify(window);
// Links open in a new tab, so following one never leaves the page (and loses
// what was typed there). The author's own target is never kept.
pagePurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A" && node.hasAttribute("href")) {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});

// Plain formatting only, for HTML shown in the page itself; the portal
// message profile below extends it.
const PLAIN_TAGS = [
  "p",
  "br",
  "div",
  "span",
  "b",
  "strong",
  "i",
  "em",
  "u",
  "s",
  "strike",
  "del",
  "ins",
  "sub",
  "sup",
  "small",
  "big",
  "tt",
  "code",
  "kbd",
  "mark",
  "abbr",
  "cite",
  "q",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "hr",
  "ul",
  "ol",
  "li",
  "dl",
  "dt",
  "dd",
  "pre",
  "blockquote",
  "table",
  "caption",
  "colgroup",
  "col",
  "thead",
  "tbody",
  "tfoot",
  "tr",
  "td",
  "th",
  "a",
  "img",
  "font",
  "center",
];

// The portal's message profile adds video and HTML5 sectioning and text tags,
// so their text keeps its layout.
const PORTAL_MESSAGE_TAGS = [
  ...PLAIN_TAGS,
  "video",
  "address",
  "article",
  "aside",
  "footer",
  "header",
  "hgroup",
  "main",
  "nav",
  "section",
  "figure",
  "figcaption",
  "bdi",
  "bdo",
  "data",
  "dfn",
  "ruby",
  "rb",
  "rp",
  "rt",
  "rtc",
  "samp",
  "time",
  "var",
  "wbr",
];

/**
 * Sanitize an email's HTML for display in the email frame.
 *
 * The frame is isolated from the page, so this keeps what makes an email look
 * right (style blocks, classes, ids) and drops the rest. Returns an empty
 * string when the browser can't sanitize, rather than the raw HTML.
 */
export function sanitizeEmailHtml(html: string | null | undefined): string {
  if (!html || !purify.isSupported) return "";
  return purify.sanitize(html, {
    USE_PROFILES: { html: true },
    // Keeps a leading <style> that would otherwise be hoisted into <head> and dropped.
    FORCE_BODY: true,
    // Forms can't be submitted from the frame; drop the controls with them.
    FORBID_TAGS: [
      "form",
      "input",
      "button",
      "select",
      "option",
      "optgroup",
      "textarea",
      "datalist",
      "fieldset",
      "legend",
      "label",
      "output",
    ],
    // rel: links open through the frame's <base target="_blank">, whose implied
    // noopener an explicit rel could undo. download: an email doesn't get to
    // choose how a link is saved.
    FORBID_ATTR: ["rel", "download"],
  });
}

/**
 * Sanitize an email quoted in a reply.
 *
 * Unlike the email frame, the quote lives in the page itself, so it keeps
 * only plain formatting: no style blocks, classes, ids, names or data
 * attributes. Inline styles stay, for the email's formatting.
 */
export function sanitizeQuotedEmail(html: string | null | undefined): string {
  if (!html || !purify.isSupported) return "";
  return purify.sanitize(html, {
    ALLOWED_TAGS: PLAIN_TAGS,
    ALLOWED_ATTR: [
      "href",
      "src",
      "alt",
      "title",
      "width",
      "height",
      "align",
      "valign",
      "style",
      "colspan",
      "rowspan",
      "span",
      "border",
      "cellpadding",
      "cellspacing",
      "bgcolor",
      "color",
      "face",
      "size",
      "dir",
      "lang",
      "start",
      "type",
    ],
    ALLOW_DATA_ATTR: false,
    ALLOW_ARIA_ATTR: false,
  });
}

/**
 * Sanitize admin-authored HTML shown in the live page (a ticket template's
 * description). Formatting, links and images only; links open in a new tab.
 * No styles, classes or ids.
 */
export function sanitizePageHtml(html: string): string {
  if (!html || !pagePurify.isSupported) return "";
  return pagePurify.sanitize(html, {
    ALLOWED_TAGS: PLAIN_TAGS,
    ALLOWED_ATTR: [
      "href",
      "src",
      "alt",
      "title",
      "width",
      "height",
      "colspan",
      "rowspan",
    ],
    ALLOW_DATA_ATTR: false,
    ALLOW_ARIA_ATTR: false,
  });
}

/**
 * Sanitize a ticket message for the customer portal, before the email frame's
 * own pass. Formatting, table layout, links, images and video only: no
 * styles, classes, ids or data attributes.
 */
export function sanitizePortalMessage(html: string): string {
  if (!html || !purify.isSupported) return "";
  return purify.sanitize(html, {
    ALLOWED_TAGS: PORTAL_MESSAGE_TAGS,
    ALLOWED_ATTR: [
      "href",
      "src",
      "alt",
      "width",
      "height",
      "colspan",
      "rowspan",
      "border",
      "cellpadding",
      "cellspacing",
      "align",
      "valign",
      "controls",
    ],
    ALLOW_DATA_ATTR: false,
    ALLOW_ARIA_ATTR: false,
  });
}
