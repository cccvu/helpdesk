<template>
  <iframe
    ref="iframeRef"
    :srcdoc="htmlContent"
    sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads"
    :title="sender ? __('Email from {0}', [sender]) : __('Email')"
    class="prose-f block h-10 max-h-[500px] w-full"
  />
</template>

<script setup lang="ts">
import { sanitizeEmailHtml } from "@/emailHtml";
import { useAppearanceStore } from "@/stores/appearance";
import { __ } from "@/translation";
import { dataTheme, getFontFamily, stripEmailColors } from "@/utils";
import { computed, onBeforeUnmount, ref, watch } from "vue";

const props = defineProps({
  content: {
    type: String,
    required: true,
  },
  // Names the frame for screen readers, which list every email frame by title.
  sender: {
    type: String,
    default: "",
  },
});

const appearance = useAppearanceStore();
const iframeRef = ref<HTMLIFrameElement | null>(null);
let resizeObserver: ResizeObserver | null = null;
let refitFrame = 0;
// Content whose height depends on the frame's (an @media (max-height) rule)
// never settles; each cycle shrinks, so unsettled shrinks in a row are capped.
const MAX_UNSETTLED_SHRINKS = 20;
let shrinks = 0;
const _content = ref(stripEmailColors(sanitizeEmailHtml(props.content)));

// Get CSS path - in dev Vite serves it directly, in prod we need the built path
const cssHref = computed(() => {
  if (import.meta.env.DEV) {
    return "/src/index.css";
  }
  // In production, find the built CSS file from the document
  const links = document.querySelectorAll('link[rel="stylesheet"]');
  for (const link of links) {
    const href = link.getAttribute("href");
    if (href?.includes("/assets/helpdesk/desk/") && href.endsWith(".css")) {
      return href;
    }
  }
  // Fallback to a reasonable path
  return "/assets/helpdesk/desk/index.css";
});

const parser = new DOMParser();
const doc = parser.parseFromString(_content.value, "text/html");

const gmailReplyToContent = doc.querySelectorAll("div.gmail_quote");
const outlookReplyToContent = doc.querySelectorAll("div#appendonsend");
const replyToContent = doc.querySelectorAll("p.reply-to-content");

if (doc.body.children.length === 0) {
  // Plain-text emails (e.g. from Thunderbird) arrive as text with newlines and no spacing losing formatting.
  const plainText = doc.body.innerHTML.replace(/\n\n/g, "\n");
  _content.value = `<div class="whitespace-pre-wrap">${plainText}</div>`;
} else if (gmailReplyToContent.length) {
  _content.value = parseReplyToContent(doc, "div.gmail_quote", true);
} else if (outlookReplyToContent.length) {
  _content.value = parseReplyToContent(doc, "div#appendonsend");
} else if (replyToContent.length) {
  _content.value = parseReplyToContent(doc, "p.reply-to-content");
}

function parseReplyToContent(
  doc: Document,
  selector: string,
  forGmail = false
) {
  function handleAllInstances(doc: Document) {
    const replyToContentElements = doc.querySelectorAll(selector);
    if (replyToContentElements.length === 0) return;
    const replyToContentElement = replyToContentElements[0];
    replaceReplyToContent(replyToContentElement, forGmail);
    handleAllInstances(doc);
  }

  handleAllInstances(doc);
  return doc.body.innerHTML;
}

function replaceReplyToContent(
  replyToContentElement: Element,
  forGmail: boolean
) {
  if (!replyToContentElement) return;
  const wrapper = doc.createElement("details");
  wrapper.classList.add("replied-content");

  const summary = doc.createElement("summary");
  summary.classList.add("collapse");
  summary.setAttribute("aria-label", __("Quoted text"));
  summary.setAttribute("title", __("Quoted text"));
  summary.textContent = "...";
  wrapper.appendChild(summary);

  if (forGmail) {
    const prevSibling = replyToContentElement.previousElementSibling;
    if (prevSibling && prevSibling.tagName === "BR") {
      prevSibling.remove();
    }
    const cloned = replyToContentElement.cloneNode(true) as Element;
    cloned.classList.remove("gmail_quote");
    wrapper.appendChild(cloned);
  } else {
    const allSiblings = Array.from(
      replyToContentElement.parentElement?.children || []
    );
    const replyToContentIndex = allSiblings.indexOf(replyToContentElement);
    const followingSiblings = allSiblings.slice(replyToContentIndex + 1);

    // Nothing follows to fold: unwrap the marker, keeping its content, so the
    // next lookup can't find it again.
    if (followingSiblings.length === 0) {
      replyToContentElement.replaceWith(
        ...Array.from(replyToContentElement.childNodes)
      );
      return;
    }

    const clonedFollowingSiblings = followingSiblings.map((sibling) =>
      sibling.cloneNode(true)
    );

    const div = doc.createElement("div");
    div.append(...clonedFollowingSiblings);
    wrapper.append(div);

    for (let i = replyToContentIndex + 1; i < allSiblings.length; i++) {
      replyToContentElement.parentElement?.removeChild(allSiblings[i]);
    }
  }

  replyToContentElement.parentElement?.replaceChild(
    wrapper,
    replyToContentElement
  );
}

const htmlContent = computed(
  () => `
  <!DOCTYPE html>
  <html>
  <head>
    <meta http-equiv="Content-Security-Policy" content="script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
    <link rel="stylesheet" href="${cssHref.value}" />
    <base target="_blank" />
    <style>
      :root {
        --bg-surface-gray-3: #ededed;
        --bg-surface-gray-4: #e2e2e2;
      }
      [data-theme='dark'] {
        --bg-surface-gray-3: #343434;
        --bg-surface-gray-4: #424242;
      }
      /* Keep the toggle's styles in step with .replied-content in index.css. */
      .replied-content .collapse {
        margin: 10px 0 10px 0;
        visibility: visible;
        cursor: pointer;
        display: flex;
        font-size: larger;
        font-weight: 700;
        height: 12px;
        line-height: 0.1;
        color: #383838;
        background: #e8eaed;
        width: 23px;
        justify-content: center;
        border-radius: 5px;
        list-style: none;
      }
      .replied-content .collapse::-webkit-details-marker {
        display: none;
      }
      .replied-content .collapse:focus-visible {
        outline: 2px solid currentColor;
        outline-offset: 2px;
      }
      .replied-content .collapse:hover {
        background: #dadce0;
      }
      [data-theme='dark'] .replied-content .collapse {
        color: #e2e2e2;
        background: #424242;
      }
      [data-theme='dark'] .replied-content .collapse:hover {
        background: #525252;
      }
      .email-content {
        display: flow-root;
        word-break: break-word;
      }
      .email-content :where(p.MsoNormal, li.MsoNormal, div.MsoNormal) {
        margin: 0;
      }
      .email-content :is(:where(img):not(:where([class~='not-prose'], [class~='not-prose'] *))) {
        border-width: 0;
      }
      .email-content :where(img):not(:where([class~='not-prose'], [class~='not-prose'] *)) {
        margin: 0;
      }
      .email-content :where(blockquote p:first-of-type):not(:where([class~='not-prose'], [class~='not-prose'] *))::before {
        content: none;
      }
      .email-content :where(blockquote p:last-of-type):not(:where([class~='not-prose'], [class~='not-prose'] *))::after {
        content: none;
      }
    </style>
  </head>
  <body>
    <div class="email-content prose-f">${_content.value}</div>
  </body>
  </html>
  `
);

watch(iframeRef, (iframe) => {
  if (iframe) {
    iframe.onload = () => {
      shrinks = 0;
      const emailContent =
        iframe.contentWindow?.document.querySelector(".email-content");
      if (!emailContent) return;

      const parent = emailContent.closest("html");
      if (!parent) return;
      parent.setAttribute("data-theme", dataTheme.value);
      appearance.applyAttributes(parent);

      const font = getFontFamily(_content.value);
      if (font) emailContent.classList.add(font);

      fitHeight(iframe);

      // Clicks inside the iframe don't bubble to the parent document, popovers/dropdowns that close on outside-click never fire.
      iframe.contentDocument?.addEventListener("pointerdown", () => {
        document.dispatchEvent(
          new PointerEvent("pointerdown", { bubbles: true })
        );
      });

      // This is to ensure that keyboard shortcuts work even when the iframe is focused. For example, pressing "r" to reply to an email should work even if the user has clicked inside the email content.
      iframe.contentDocument?.addEventListener("keydown", (e) => {
        // A focused quote toggle owns its keys, as a focused input does.
        if ((e.target as Element | null)?.closest?.("summary")) return;
        document.dispatchEvent(
          new KeyboardEvent("keydown", {
            key: e.key,
            code: e.code,
            ctrlKey: e.ctrlKey,
            metaKey: e.metaKey,
            shiftKey: e.shiftKey,
            altKey: e.altKey,
            bubbles: true,
          })
        );
      });

      // Refit when the content's height changes (a quote expands or
      // collapses). Safari doesn't run listeners the parent adds inside a
      // sandboxed frame, so the size is observed from the parent.
      resizeObserver?.disconnect();
      resizeObserver = new ResizeObserver(() => scheduleRefit(iframe));
      resizeObserver.observe(emailContent);
    };
  }
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
  cancelAnimationFrame(refitFrame);
});

watch(dataTheme, (theme) => {
  const html = iframeRef.value?.contentDocument?.documentElement;
  if (html) html.setAttribute("data-theme", theme);
});

// Text size and font change the content's height.
watch(
  () => appearance.htmlAttributes,
  () => {
    const iframe = iframeRef.value;
    const html = iframe?.contentDocument?.documentElement;
    if (!iframe || !html) return;
    appearance.applyAttributes(html);
    fitHeight(iframe);
  }
);

// Measuring lays the content out, which starts loading any font it now uses
// (a font chosen in Appearance loads on first use); measure again once loaded.
function fitHeight(iframe: HTMLIFrameElement) {
  const doc = iframe.contentDocument;
  if (!doc) return;
  refit(iframe);
  doc.fonts?.ready.then(() => {
    if (iframe.contentDocument === doc) refit(iframe);
  });
}

// A new height can change the content's (vh, @media); the observer may miss a
// size that changed and changed back, so every change re-measures next frame.
function refit(iframe: HTMLIFrameElement) {
  const doc = iframe.contentDocument;
  const height = doc ? contentHeight(doc) : null;
  if (height !== null && setFrameHeight(iframe, height)) scheduleRefit(iframe);
}

function scheduleRefit(iframe: HTMLIFrameElement) {
  if (refitFrame) return;
  refitFrame = requestAnimationFrame(() => {
    refitFrame = 0;
    refit(iframe);
  });
}

// The wrapper's bottom, not the document's height: mail that sets
// html, body { height: 100% } would tie that to the frame's own height.
function contentHeight(doc: Document): number | null {
  const win = doc.defaultView;
  const wrapper = doc.querySelector(".email-content");
  if (!win || !wrapper) return null;
  let bottom = wrapper.getBoundingClientRect().bottom + win.scrollY;
  for (const el of [doc.body, doc.documentElement]) {
    const style = win.getComputedStyle(el);
    bottom +=
      (parseFloat(style.paddingBottom) || 0) +
      (parseFloat(style.borderBottomWidth) || 0) +
      (parseFloat(style.marginBottom) || 0);
  }
  return Math.ceil(bottom) + 1;
}

function setFrameHeight(iframe: HTMLIFrameElement, height: number): boolean {
  const current = parseFloat(iframe.style.height || "0");
  // Without the 1px tolerance, content sized to the frame (100vh) would grow
  // it a pixel at a time.
  if (Math.abs(height - current) <= 1) {
    shrinks = 0; // settled: later shrinks are the reader's (a quote closes)
    return false;
  }
  if (height < current) {
    if (shrinks >= MAX_UNSETTLED_SHRINKS) return false;
    shrinks++;
  }
  iframe.style.height = height + "px";
  return true;
}
</script>
