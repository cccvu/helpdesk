import posixpath
import re
from html import unescape
from urllib.parse import unquote, urlsplit

import frappe
from bs4 import BeautifulSoup
from frappe.email.email_body import EMBED_PATTERN

# Attributes an element loads a file from when a browser shows it
FILE_URL_ATTRIBUTES = (
    "src",
    "srcset",
    "poster",
    "href",
    "xlink:href",
    "data",
    "background",
    "imagesrcset",
    "content",
)
# Attributes read as CSS, where url() loads a file: style and SVG presentation
CSS_URL_ATTRIBUTES = (
    "style",
    "fill",
    "stroke",
    "clip-path",
    "mask",
    "filter",
    "marker-start",
    "marker-mid",
    "marker-end",
    "cursor",
)
# Attributes removed alone when they name a private file: each loads it in the
# background, ping when a link is followed
BACKGROUND_URL_ATTRIBUTES = ("ping", *CSS_URL_ATTRIBUTES)
# Links: a reader opens their file by choice, and signs in to see a private one
LINK_TAGS = ("a", "area")
# A CSS escape: a backslash, then 1 to 6 hex digits and one optional space, or
# any one character. Anchored at the backslash, each match reads 8 at most.
CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})[ \t\n\r\f]?|(.))", re.S)
# Read left to right, a CSS comment, escape or string (group 1 or 2), each to
# its end or the text's; as in CSS, a line break ends a string unless an escape
# takes it. A match can't fail once started, and inside a string a character
# and an escape start differently, so nothing is read twice.
CSS_TOKEN = re.compile(
    r"""/\*.*?(?:\*/|\Z)|\\."""
    r"""|"([^"\\\n\r\f]*(?:\\(?:[0-9a-fA-F]{1,6}[ \t\n\r\f]?|.)[^"\\\n\r\f]*)*)"?"""
    r"""|'([^'\\\n\r\f]*(?:\\(?:[0-9a-fA-F]{1,6}[ \t\n\r\f]?|.)[^'\\\n\r\f]*)*)'?""",
    re.S,
)
# What follows a "(" up to the next parenthesis: an unquoted url(), whatever
# the function's name is spelled as. Escapes are skipped whole; a match can't
# fail once started and ends where the next one may start.
CSS_PARENTHESIZED = re.compile(r"\(([^()\\]*(?:\\.[^()\\]*)*)", re.S)
# What may separate a meta refresh's delay, "url=" and URL
REFRESH_SEPARATORS = str.maketrans(",;=", "   ")
# Characters browsers drop anywhere in a URL: tab, line feed, carriage return
URL_DROPPED = {9: None, 10: None, 13: None}


def can_read_file_url(file_url: str, user: str | None = None) -> bool:
    """True when `user` (default: the session user) can read at least one File
    whose file_url is exactly `file_url`.

    This is the rule private file downloads use (frappe's `find_file_by_url`):
    rows that share a URL through content dedupe each grant access, so one
    readable row is enough.
    """
    if not file_url:
        return False
    user = user or frappe.session.user
    rows = frappe.get_all(
        "File", filters={"file_url": file_url}, fields=["name", "file_url"]
    )
    for row in rows:
        # the database compares case-insensitively; paths on disk don't
        if row.file_url != file_url:
            continue
        if frappe.get_doc("File", row.name).has_permission("read", user=user):
            return True
    return False


def disarm_embeds(html: str, keep: set[str] | frozenset[str] = frozenset()) -> str:
    """Break every `embed="<path>"` in `html` whose path isn't in `keep`.

    Frappe's mail builder reads every such path from disk into the mail,
    without a permission check, wherever the text appears in the HTML: on any
    tag, in an attribute value or as plain text (`EMBED_PATTERN` in
    frappe.email.email_body). `keep` holds decoded paths; each matched path
    is unescaped once, as the mail builder reads it, and never `keep` again:
    a decoded name can itself look like an entity. A zero-width space after "embed" stops the pattern
    matching, and survives the HTML being parsed and written again. Every
    position a match can start at is checked, so overlapping matches can't
    hide one another.
    """
    if not html:
        return html
    cuts = []
    pos = 0
    while match := EMBED_PATTERN.search(html, pos):
        if unescape(match.group(1)) not in keep:
            cuts.append(match.start() + len("embed"))
        pos = match.start() + 1
    if not cuts:
        return html
    # one join: inserting at each cut would copy the string once per match
    bounds = [0, *cuts, len(html)]
    return "\u200b".join(html[a:b] for a, b in zip(bounds, bounds[1:]))


def remove_private_media(html: str) -> tuple[str, bool]:
    """`html` without what would show a private file, and whether any was
    removed: every element but a link (`a`, `area`) with a URL attribute
    (FILE_URL_ATTRIBUTES) that names one, every `style` element whose CSS names
    one, and every attribute in BACKGROUND_URL_ATTRIBUTES that does.

    A private file shows only to those who may read it, and a reply's mail
    embeds it for every recipient. Text that can't name one, with no "private"
    and no backslash (which may start a CSS escape) even after decoding
    entities and percent-encoding, is returned as it is, unparsed; so is text
    in which nothing is found.
    """
    if not html:
        return html, False
    text = _url_text(html)
    if "private" not in text and "\\" not in text:
        return html, False
    soup = BeautifulSoup(
        html, "html.parser", on_duplicate_attribute=_keep_private_duplicate
    )
    removed = False
    # a list, made before anything is removed: a removed element's descendants
    # are still visited, harmlessly
    for tag in soup.find_all(True):
        if tag.name not in LINK_TAGS and _loads_private_file(tag):
            # extract, not decompose: a removed video may hold a removed source
            tag.extract()
            removed = True
            continue
        for attribute in BACKGROUND_URL_ATTRIBUTES:
            if _names_private_file(attribute, tag.get(attribute)):
                del tag[attribute]
                removed = True
    return (str(soup), True) if removed else (html, False)


def _keep_private_duplicate(attributes: dict, name: str, value: str) -> None:
    """A browser reads a repeated attribute's first value; a later one that
    names a private file is kept instead, so it is found."""
    if _names_private_file(name, value):
        attributes[name] = value


def _loads_private_file(tag) -> bool:
    if tag.name == "style":
        css = "".join(tag.strings)
        # inside an SVG, a style element's entities are decoded first
        decoded = unescape(css)
        if _css_names_private_file(css) or (
            decoded != css and _css_names_private_file(decoded)
        ):
            return True
    return any(
        _names_private_file(attribute, tag.get(attribute))
        for attribute in FILE_URL_ATTRIBUTES
    )


def _names_private_file(attribute: str, value) -> bool:
    if isinstance(value, list):
        value = " ".join(value)
    if not value:
        return False
    if attribute in CSS_URL_ATTRIBUTES:
        return _css_names_private_file(value)
    urls = [value]
    if attribute in ("srcset", "imagesrcset", "ping"):
        # each candidate's URL is a run of non-space characters, without the
        # commas around it
        urls += [part.strip(",") for part in value.split()]
    elif attribute == "content":
        # a refresh's URL follows a ";", "," or space, maybe after "url=" and a
        # quote
        urls += [
            part.strip("'\"")
            for part in value.translate(REFRESH_SEPARATORS).split()
        ]
    return any(_is_private_file_url(url) for url in urls)


def _css_names_private_file(css: str) -> bool:
    """Whether a URL in `css` (a string, or what a parenthesis holds, as in an
    unquoted url()) can name a private file. Escapes are decoded first, so
    "\\70 rivate" counts; the word alone (a font's name) doesn't."""
    if not css:
        return False
    # as CSS reads it, a CRLF is one line break: an escape can't split it
    css = css.replace("\r\n", "\n")
    if "private" not in _url_text(_css_unescape(css)):
        return False
    values = {
        string
        for match in CSS_TOKEN.finditer(css)
        for string in match.groups()
        if string is not None
    }
    values.update(CSS_PARENTHESIZED.findall(css))
    return any(_is_private_file_url(_css_unescape(value)) for value in values)


def _css_unescape(css: str) -> str:
    return CSS_ESCAPE.sub(_css_unescaped, css) if "\\" in css else css


def _css_unescaped(match: re.Match) -> str:
    if match.group(2) is not None:
        # an escaped line break joins a string's lines
        return "" if match.group(2) in "\n\r\f" else match.group(2)
    code = int(match.group(1), 16)
    # as CSS reads them: NUL, surrogates and code points past Unicode are U+FFFD
    if code == 0 or 0xD800 <= code <= 0xDFFF or code > 0x10FFFF:
        return "\ufffd"
    return chr(code)


def _is_private_file_url(url: str) -> bool:
    """Whether `url`, on this or any site, can name a private file; errs
    towards yes."""
    # browsers drop these anywhere in a URL, and read a backslash as a slash
    url = url.translate(URL_DROPPED).strip().replace("\\", "/")
    try:
        path = urlsplit(url).path
    except ValueError:
        path = url
    # the server resolves dot segments and repeated slashes after decoding
    path = posixpath.normpath("/" + _unquote(path).lower()) + "/"
    return "/private/files/" in path or "/private/files/" in _unquote(url).lower()


def _url_text(html: str) -> str:
    """`html` read as _is_private_file_url reads a URL in it, at least: entities
    and percent-encoding decoded, dropped characters removed, lower case. CSS
    escapes aren't decoded; a caller that may meet them looks for a backslash."""
    text = _unquote(unescape(html).translate(URL_DROPPED))
    return text.translate(URL_DROPPED).lower()


def _unquote(text: str, rounds: int = 3) -> str:
    """`text` percent-decoded until it stops changing, at most `rounds` times."""
    for _attempt in range(rounds):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return text
