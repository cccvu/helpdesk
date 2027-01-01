// A media tag name followed by whitespace, "/" or ">": <img but not <imgx.
const MEDIA_TAG = /<(?:img|video|picture|source)(?=[\s/>])/i;
const MEDIA_FILE = /^(?:image|video)\//i;

/**
 * True when a paste would bring images or video: media tags in the HTML or
 * text (markdown renders tags), markdown image syntax, or an image or video file.
 * @param {unknown} html
 * @param {unknown} text
 * @param {readonly unknown[]} [fileTypes] MIME types of the pasted files
 * @returns {boolean}
 */
export function clipboardCarriesMedia(html, text, fileTypes = []) {
  if (typeof html === "string" && MEDIA_TAG.test(html)) return true;
  if (typeof text === "string" && (text.includes("![") || MEDIA_TAG.test(text))) {
    return true;
  }
  return (
    Array.isArray(fileTypes) &&
    fileTypes.some((type) => typeof type === "string" && MEDIA_FILE.test(type))
  );
}
