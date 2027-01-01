// A media tag name followed by whitespace, "/" or ">": <img but not <imgx.
// Parsers read <image> as <img>.
const MEDIA_TAG = /<(?:img|image|video|picture|source)(?=[\s/>])/i;
const MEDIA_FILE = /^(?:image|video)\//i;
// The clipboard shape HandleExcelPaste (tiptap-extensions.ts) takes over; keep
// in step with it. Excel adds a PNG of the cells that it never inserts.
const EXCEL_TYPES = ["Files", "text/html", "text/plain", "text/rtf"];

/**
 * True when the clipboard's types are the Excel shape HandleExcelPaste handles.
 * @param {unknown} types `DataTransfer.types` as an array
 * @returns {boolean}
 */
export function isExcelClipboard(types) {
  return Array.isArray(types) && EXCEL_TYPES.every((type) => types.includes(type));
}

/**
 * True when a paste would bring images or video: media tags in the HTML or
 * text (markdown renders tags), markdown image syntax, or an image or video
 * file, unless the clipboard is Excel's shape.
 * @param {unknown} html
 * @param {unknown} text
 * @param {readonly unknown[]} [fileTypes] MIME types of the pasted files
 * @param {readonly unknown[]} [types] the clipboard's `DataTransfer.types`
 * @returns {boolean}
 */
export function clipboardCarriesMedia(html, text, fileTypes = [], types = []) {
  if (typeof html === "string" && MEDIA_TAG.test(html)) return true;
  if (typeof text === "string" && (text.includes("![") || MEDIA_TAG.test(text))) {
    return true;
  }
  if (isExcelClipboard(types)) return false;
  return (
    Array.isArray(fileTypes) &&
    fileTypes.some((type) => typeof type === "string" && MEDIA_FILE.test(type))
  );
}
