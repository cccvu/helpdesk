import posixpath
from html import unescape
from urllib.parse import unquote, urlsplit

import frappe
from bs4 import BeautifulSoup
from frappe.email.email_body import EMBED_PATTERN

# Elements, and their attributes, a browser loads media from when it shows HTML
MEDIA_TAGS = ("img", "video", "source")
MEDIA_URL_ATTRIBUTES = ("src", "srcset", "poster")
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
    """`html` without its img, video and source elements whose src, srcset or
    poster names a private file, and whether any was removed.

    A private file shows only to those who may read it, and a reply's mail
    embeds it for every recipient. Text that can't name one (no "private",
    even after decoding) is returned as it is, unparsed; so is text in which
    no such element is found.
    """
    if not html or "private" not in _url_text(html):
        return html, False
    soup = BeautifulSoup(html, "html.parser")
    private = [
        tag
        for tag in soup.find_all(MEDIA_TAGS)
        if any(
            _is_private_file_url(url)
            for attribute in MEDIA_URL_ATTRIBUTES
            for url in _media_urls(tag.get(attribute), attribute)
        )
    ]
    if not private:
        return html, False
    for tag in private:
        # extract, not decompose: a removed video may hold a removed source
        tag.extract()
    return str(soup), True


def _media_urls(value, attribute: str) -> list[str]:
    if isinstance(value, list):
        value = " ".join(value)
    if not value:
        return []
    if attribute != "srcset":
        return [value]
    # each comma-separated candidate is a URL, then an optional size
    return [part.split()[0] for part in value.split(",") if part.split()]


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
    and percent-encoding decoded, dropped characters removed, lower case."""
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
