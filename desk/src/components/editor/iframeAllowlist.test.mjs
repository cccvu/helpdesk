import assert from "node:assert/strict";
import { test } from "node:test";

import {
  allowlistHosts,
  canonicalIframeSrc,
  isAllowedIframeSrc,
  YOUTUBE_EMBEDS,
} from "./iframeAllowlist.js";

const allowed = (src) => isAllowedIframeSrc(src, YOUTUBE_EMBEDS);

test("keeps YouTube embed URLs, with or without a query string", () => {
  assert.equal(allowed("https://www.youtube.com/embed/dQw4w9WgXcQ"), true);
  assert.equal(
    allowed("https://www.youtube.com/embed/dQw4w9WgXcQ?rel=0&start=30"),
    true
  );
  assert.equal(
    allowed("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ"),
    true
  );
  assert.equal(
    allowed("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?list=PL1"),
    true
  );
  assert.equal(allowed("https://WWW.YouTube.com/embed/abc"), true);
  assert.equal(allowed("HTTPS://www.youtube.com/embed/abc"), true);
  assert.equal(allowed("  https://www.youtube.com/embed/abc"), true);
  // Encoded characters are only refused in the path, not the query.
  assert.equal(
    allowed("https://www.youtube.com/embed/abc?origin=https%3A%2F%2Fx.test"),
    true
  );
});

test("the default https port is the same URL", () => {
  // URL drops :443 for https, so this is the allowed embed itself.
  assert.equal(allowed("https://www.youtube.com:443/embed/abc"), true);
});

test("rejects other embed platforms", () => {
  for (const src of [
    "https://player.vimeo.com/video/123",
    "https://vimeo.com/123",
    "https://codepen.io/user/embed/abc",
    "https://codesandbox.io/embed/abc",
    "https://embed.figma.com/design/abc",
    "https://www.figma.com/embed?url=x",
    "https://docs.google.com/document/d/abc/preview",
    "https://drive.google.com/file/d/abc/preview",
    "https://www.notion.so/page",
  ]) {
    assert.equal(allowed(src), false, src);
  }
});

test("rejects YouTube pages that are not the embed player", () => {
  for (const src of [
    "https://www.youtube.com/watch?v=abc",
    "https://www.youtube.com/playlist?list=PL1",
    "https://youtu.be/abc",
    "https://m.youtube.com/embed/abc",
    "https://youtube.com/embed/abc",
    "https://www.youtube.com/",
    "https://www.youtube.com/embed",
    "https://www.youtube.com/embedded/abc",
  ]) {
    assert.equal(allowed(src), false, src);
  }
});

test("rejects http, other ports and credentials", () => {
  assert.equal(allowed("http://www.youtube.com/embed/abc"), false);
  assert.equal(allowed("https://www.youtube.com:8443/embed/abc"), false);
  assert.equal(allowed("https://user:pw@www.youtube.com/embed/abc"), false);
  assert.equal(allowed("https://user@www.youtube.com/embed/abc"), false);
});

test("path tricks can't leave the embed prefix", () => {
  for (const src of [
    "https://www.youtube.com/embed/../watch?v=abc",
    "https://www.youtube.com/embed/%2e%2e/watch?v=abc",
    "https://www.youtube.com/embed/..%2Fwatch",
    "https://www.youtube.com/embed/abc%2F..%2F..%2Fwatch",
    "https://www.youtube.com/embed%2Fabc",
    "https://www.youtube.com/embed/..%5Cwatch",
    "https://www.youtube.com/embed\\..\\watch",
  ]) {
    assert.equal(allowed(src), false, src);
  }
});

test("rejects lookalike hosts", () => {
  for (const src of [
    "https://www.youtube.com.evil.test/embed/abc",
    "https://evilyoutube.com/embed/abc",
    "https://www.youtube.com./embed/abc",
    "https://evil.test/https://www.youtube.com/embed/abc",
  ]) {
    assert.equal(allowed(src), false, src);
  }
});

test("rejects script, data, relative and protocol-relative sources", () => {
  for (const src of [
    "javascript:alert(1)//https://www.youtube.com/embed/abc",
    "data:text/html,<script>alert(1)</script>",
    "/embed/abc",
    "/embed/x",
    "embed/abc",
    "//www.youtube.com/embed/abc",
    "//www.youtube.com/embed/x",
    // A page's browser resolves these against its own origin.
    "https:www.youtube.com/embed/x",
    "https:/www.youtube.com/embed/x",
    "https:\\www.youtube.com/embed/x",
    "HTTPS:www.youtube.com/embed/x",
    "",
  ]) {
    assert.equal(allowed(src), false, src);
  }
});

test("non-strings and an empty list allow nothing", () => {
  for (const src of [null, undefined, 42, {}, ["https://www.youtube.com/embed/abc"]]) {
    assert.equal(allowed(src), false);
  }
  assert.equal(isAllowedIframeSrc("https://www.youtube.com/embed/abc", []), false);
  assert.equal(
    isAllowedIframeSrc("https://www.youtube.com/embed/abc", undefined),
    false
  );
});

const canonical = (src) => canonicalIframeSrc(src, YOUTUBE_EMBEDS);

test("canonicalIframeSrc keeps an allowed src as it is", () => {
  for (const src of [
    "https://www.youtube.com/embed/abc?start=3#t",
    "https://WWW.YouTube.com/embed/abc",
    "https://www.youtube-nocookie.com/embed/abc",
  ]) {
    assert.equal(canonical(src), src);
  }
});

test("canonicalIframeSrc rewrites http and bare or m. hosts to the allowed form", () => {
  for (const [src, expected] of [
    ["https://youtube.com/embed/abc", "https://www.youtube.com/embed/abc"],
    [
      "https://m.youtube.com/embed/abc?rel=0#x",
      "https://www.youtube.com/embed/abc?rel=0#x",
    ],
    ["http://www.youtube.com/embed/abc", "https://www.youtube.com/embed/abc"],
    ["HTTP://YouTube.com/embed/abc", "https://www.youtube.com/embed/abc"],
    ["http://m.youtube.com/embed/abc", "https://www.youtube.com/embed/abc"],
    [
      "https://youtube-nocookie.com/embed/abc",
      "https://www.youtube-nocookie.com/embed/abc",
    ],
    [
      "http://m.youtube-nocookie.com/embed/abc",
      "https://www.youtube-nocookie.com/embed/abc",
    ],
  ]) {
    assert.equal(canonical(src), expected, src);
    assert.equal(allowed(expected), true, expected);
  }
});

test("canonicalIframeSrc refuses what no alias makes allowed", () => {
  for (const src of [
    "https://www.youtube.com/watch?v=abc",
    "https://music.youtube.com/embed/abc",
    "https://m.www.youtube.com/embed/abc",
    "https://m.evil.test/embed/abc",
    "https://youtube.com.evil.test/embed/abc",
    "https://youtube.com:8443/embed/abc",
    "http://youtube.com:8080/embed/abc",
    "https://user@youtube.com/embed/abc",
    "https://youtube.com/embed/..%2Fwatch",
    "http://youtube.com/embed/../watch",
    "ftp://youtube.com/embed/abc",
    "//youtube.com/embed/abc",
    "http:youtube.com/embed/abc",
    "https:m.youtube.com/embed/abc",
    "/embed/abc",
    "",
    null,
    42,
  ]) {
    assert.equal(canonical(src), null, String(src));
  }
  assert.equal(canonicalIframeSrc("https://youtube.com/embed/abc", []), null);
  assert.equal(
    canonicalIframeSrc("https://youtube.com/embed/abc", undefined),
    null
  );
});

test("canonicalIframeSrc only adds www. where a prefix uses it", () => {
  const prefixes = ["https://player.example.test/embed/"];
  assert.equal(
    canonicalIframeSrc("http://player.example.test/embed/a", prefixes),
    "https://player.example.test/embed/a"
  );
  assert.equal(canonicalIframeSrc("https://example.test/embed/a", prefixes), null);
  assert.equal(canonicalIframeSrc("https://m.player.example.test/embed/a", prefixes), null);
});

test("allowlistHosts gives unique hosts without a leading www.", () => {
  assert.deepEqual(allowlistHosts(YOUTUBE_EMBEDS), [
    "youtube.com",
    "youtube-nocookie.com",
  ]);
  assert.deepEqual(
    allowlistHosts([
      "https://www.youtube.com/embed/",
      "https://www.youtube.com/other/",
      "not a url",
    ]),
    ["youtube.com"]
  );
  assert.deepEqual(allowlistHosts([]), []);
});
