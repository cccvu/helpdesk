import assert from "node:assert/strict";
import { test } from "node:test";

import { clipboardCarriesMedia } from "./clipboardMedia.js";

test("media tags in the HTML count, whatever their case", () => {
  for (const html of [
    '<p>hi</p><img src="https://example.com/a.png">',
    "<IMG SRC=x>",
    "<img/src=x>",
    "<img\nsrc=x>",
    '<video src="a.mp4"></video>',
    "<picture><source srcset=a.webp></picture>",
    "<Source src=a.mp4>",
  ]) {
    assert.equal(clipboardCarriesMedia(html, ""), true, html);
  }
});

test("plain rich text carries no media", () => {
  for (const html of [
    "<p>Hello <b>there</b></p>",
    "<imgx>",
    "<p>&lt;img src=x&gt;</p>",
    "<a href=image.png>image</a>",
    "<svg><image href=x /></svg>",
    "<sourcecode>",
    "<img",
    "",
  ]) {
    assert.equal(clipboardCarriesMedia(html, "just text"), false, html);
  }
});

test("markdown image syntax in the text counts", () => {
  assert.equal(clipboardCarriesMedia("", "see ![logo](https://x.test/a.png)"), true);
  assert.equal(clipboardCarriesMedia(undefined, "![]("), true);
  assert.equal(clipboardCarriesMedia("", "[link](https://x.test) !"), false);
});

test("media tags in plain text count: pasted markdown renders them", () => {
  assert.equal(clipboardCarriesMedia("", 'hi <img src="https://x.test/a.png">'), true);
  assert.equal(clipboardCarriesMedia(undefined, "<video src=a.mp4>"), true);
  assert.equal(clipboardCarriesMedia("", "a < b and imgs > 2"), false);
});

test("image and video files count, other files don't", () => {
  assert.equal(clipboardCarriesMedia("", "", ["image/png"]), true);
  assert.equal(clipboardCarriesMedia("", "", ["Video/MP4"]), true);
  assert.equal(clipboardCarriesMedia("", "", ["application/pdf", "text/csv"]), false);
  assert.equal(clipboardCarriesMedia("", "", []), false);
});

test("non-string input carries no media", () => {
  assert.equal(clipboardCarriesMedia(null, null), false);
  assert.equal(clipboardCarriesMedia(42, {}, "image/png"), false);
  assert.equal(clipboardCarriesMedia(undefined, undefined, [null, 7]), false);
});

test("long hostile HTML is scanned in linear time", () => {
  const html = "<im<vide<pictur<sourc".repeat(200_000);
  const started = process.hrtime.bigint();
  assert.equal(clipboardCarriesMedia(html, "!".repeat(1_000_000)), false);
  const elapsedMs = Number(process.hrtime.bigint() - started) / 1e6;
  assert.ok(elapsedMs < 1000, `took ${elapsedMs} ms`);
});
