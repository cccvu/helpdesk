import json
import re

import frappe
import html5lib
from bleach._vendor.html5lib.treebuilders import getTreeBuilder
from bleach.html5lib_shim import BleachHTMLParser
from frappe import _
from frappe.utils import cstr
from frappe.utils.html_utils import (
    acceptable_elements,
    mathml_elements,
    sanitize_html,
    svg_elements,
)

from helpdesk.extends.setup_flags import setting_up

# Where a browser starts a tag, an end tag or a comment; any other "<" is text,
# so plain prose such as "a < b" or "5 > 4" is kept as typed.
MARKUP = re.compile(r"<[A-Za-z/!?]")

# Field types Frappe's BaseDocument._sanitize_content never sanitizes, plus JSON.
# JSON is not in Frappe's list: Frappe's sanitize_html returns a JSON value
# unchanged (its is_json early return), so a JSON field is never bleached there.
# always_sanitize=True bypasses that early return, so without this a JSON field's
# value (structured config, never rendered as HTML) would be escaped on every
# save. A JSON-shaped *string* in a Data/Text/Text Editor field is still
# sanitized: only the "JSON" fieldtype is skipped, not JSON-looking content.
NON_HTML_FIELDTYPES = {"Attach", "Attach Image", "Barcode", "Code", "JSON"}

# A character that is markup once a browser has decoded an attribute value or an
# element's text. sanitize_html stores them there as "&lt;" and "&gt;".
DECODED_MARKUP = re.compile(r"[<>]")

# How the desk's Quill splits a class attribute into class names: JavaScript's
# \s, which includes U+FEFF where Python's str.split() does not. This is a
# superset of it, so every name Quill sees is checked. Joining the names kept
# with spaces can show Quill a name it didn't split before, but never an
# unchecked one.
CLASS_SEPARATOR = re.compile(r"[\s\ufeff]+")

# Class names Quill turns into an embed whatever the element's tag: ql-video
# into an unsandboxed iframe of the element's src, ql-formula (with a
# data-value) into a formula, which needs KaTeX and throws without it.
QUILL_EMBED_CLASSES = frozenset({"ql-video", "ql-formula"})

# Fields that hold JSON whose strings the desk can render as HTML: the workspace
# editor puts its blocks' text into innerHTML, the list view shows a saved
# filter's field name in a message as HTML, and the Kanban view shows a board's
# unknown card field (msgprint "Unknown Column: {0}") and filter field
# ("Invalid filter: {0}") as HTML. A JSON escape ("\u003c") hides markup from
# MARKUP, and sanitizing the JSON text as HTML mangles its quotes, so each
# string in it is sanitized instead (sanitize_json_html). An entry here is
# sanitized whatever its fieldtype: the Kanban Board's are Code fields, which
# are otherwise never sanitized.
JSON_HTML_FIELDS = {
    ("Workspace", "content"),
    ("List Filter", "filters"),
    ("Kanban Board", "fields"),
    ("Kanban Board", "filters"),
}

# Fields their controller sanitizes itself (ignore_xss_filter, so the hook
# otherwise leaves them alone) but that the desk loads into a Text Editor: /app's
# timeline puts every comment into a mention-enabled editor for every viewer.
# The hook still drops decoded markup from them (drop_markup_data). Each maps to
# the disallowed_tags its controller passes sanitize_html, which change how
# deeply that parse nests (check_markup_depth).
CONTROLLER_SANITIZED_FIELDS = {("Comment", "content"): ("form", "input", "button")}

# Deeper JSON in a JSON_HTML_FIELDS value is refused rather than walked: real
# values nest a few levels (a workspace block's data), and a depth near the
# recursion limit would otherwise escape the check.
MAX_JSON_DEPTH = 32

# HTML5 tree construction (bleach's, and drop_markup_data's) takes time
# quadratic in a value's element nesting and in its text tokens, so a value past
# these limits is refused before it is parsed (MarkupLimitError).
MAX_MARKUP_LENGTH = 500_000
MAX_MARKUP_DEPTH = 512
# Every element a parse opens, reopened formatting ones included (they can far
# outnumber the tags); bleach's writer also walks siblings in quadratic time.
MAX_MARKUP_ELEMENTS = 20_000
# Every value checked in one web request, both hook passes counted: bounds the
# parse work one request can cause, however many fields or rows it saves.
MAX_REQUEST_MARKUP = 2 * MAX_MARKUP_LENGTH

# A check_markup_depth parse: drop_markup_data's own of a value not sanitized
# first, whose HTML5 parse nests tags bleach escapes, then bleach's of that tree
# written out, which can nest deeper still.
DROP_MARKUP_DATA = "drop_markup_data"

# The tags Frappe's sanitize_html passes bleach (copied: it builds them inline).
_SANITIZE_TAGS = frozenset(
    {
        *acceptable_elements,
        *svg_elements,
        *mathml_elements,
        "html",
        "head",
        "meta",
        "link",
        "body",
        "style",
        "o:p",
    }
)

# The fields that place a child row under its parent document.
ROW_PARENT = ("parenttype", "parent", "parentfield")

# How bleach.clean, which sanitize_html uses, writes HTML.
_SERIALIZER_OPTIONS = {
    "quote_attr_values": "always",
    "omit_optional_tags": False,
    "escape_lt_in_attrs": True,
    "resolve_entities": False,
    "alphabetical_attributes": False,
}


def sanitize_html_fields(doc, method=None):
    """Force-sanitize every HTML-bearing field on save, closing Frappe v15's gaps.

    Frappe v15's sanitize_html returns a value unchanged when it parses as JSON,
    and when BeautifulSoup finds no tag in it (for example "<!--><img ...>-->",
    which browsers end at "<!-->" and build live elements from). /app renders
    several stored fields as HTML in the live page (the Text Editor formatter's
    jQuery $(value), and list, report and timeline views after
    remove_script_and_style, which keeps on* handlers), so such a value runs
    there. This follows Frappe's own BaseDocument._sanitize_content field
    selection but forces sanitization with always_sanitize=True. It runs on
    before_validate (which ignore_validate keeps) and again on before_save, after
    a controller's validate may fill a field in (e.g. a Communication's sender
    name from its Contact), and it covers child-table rows too, which Frappe
    sanitizes in _validate but doc_events["*"] does not reach on its own.

    Two deliberate departures from _sanitize_content, both forced by
    always_sanitize=True:

    - It does not copy Frappe's "<!-- markdown -->" and-no-tag skip. That skip
      relies on the same tagless check that is the very gap this closes, so an
      attacker who prefixes the sentinel to a tagless payload would keep its
      skip. sanitize_html keeps HTML comments (strip_comments=False), so the
      markdown sentinel survives sanitization and the content stays markdown.

    - It skips a field with no meta (a default column such as name, or the JSON
      _comments/_assign columns on a special doctype) rather than sanitizing it
      as Frappe's else branch does. Under always_sanitize those JSON-shaped
      columns, which Frappe spares through its is_json early return, would be
      escaped and corrupted; the residual gap (a meta-less name holding markup)
      has no known HTML sink.

    A value too long or nested too deeply to parse in bounded time is refused
    before any parse (MarkupLimitError), unless it is unchanged from the stored
    document, which is then left as stored.

    Two additions on top of sanitize_html, for markup it keeps but the desk
    turns back into live HTML: data-* values, mention text with markup and
    Quill's embed classes (drop_markup_data), and JSON fields whose strings are
    HTML (JSON_HTML_FIELDS).

    Upstream develop closes both v15 gaps (frappe/frappe#41626 and
    has_html_tags); drop this, and the Communication recipient guard beside it,
    once version-15 has them. drop_markup_data can go once Frappe's mention
    blot writes its values as text and its Text Editor no longer registers
    Quill's video and formula formats, and each JSON_HTML_FIELDS entry once the
    desk escapes what it renders from that field (the workspace blocks, the
    list view's filter message, the Kanban view's column and filter messages).
    """
    if frappe.flags.in_install:
        return
    _sanitize_doc(doc, before=doc.get_doc_before_save())
    for child in doc.get_all_children():
        _sanitize_doc(child)


def _sanitize_doc(doc, before=None):
    """Sanitize doc's fields. A field of before (the stored document) that is
    unchanged and over a markup limit is left as stored, so it can't block an
    unrelated edit; child rows have no before and always fail closed."""
    meta = doc.meta
    # Read stored columns directly: get_valid_dict would also reject values
    # the controller converts later in validate (a list in a JSON-text field)
    for fieldname in meta.get_valid_columns():
        df = meta.get_field(fieldname)
        if not df or df.get("is_virtual"):
            continue
        value = _stored_text(df, doc.get(fieldname))
        if value is None:
            continue
        is_json_html = (doc.doctype, fieldname) in JSON_HTML_FIELDS
        if not is_json_html and not MARKUP.search(value):
            continue
        fieldtype = df.get("fieldtype")
        label = _(df.get("label") or fieldname)
        unchanged = before is not None and (
            _stored_text(df, before.get(fieldname)) == value
        )
        if (doc.doctype, fieldname) in CONTROLLER_SANITIZED_FIELDS:
            if _refused(value, label, unchanged, (DROP_MARKUP_DATA,)):
                continue
            cleaned = drop_markup_data(value)
            # The controller's validate parses the result next, with its own tags.
            tags = CONTROLLER_SANITIZED_FIELDS[(doc.doctype, fieldname)]
            if _refused(cleaned, label, unchanged, (tags,), count=False):
                continue
            doc.set(fieldname, cleaned)
            continue
        if (
            df.get("ignore_xss_filter")
            or (fieldtype in NON_HTML_FIELDTYPES and not is_json_html)
            or (
                fieldtype in ("Data", "Small Text", "Text")
                and df.get("options") == "Email"
            )
            or doc.docstatus.is_cancelled()
            or (doc.docstatus.is_submitted() and not df.get("allow_on_submit"))
        ):
            continue
        if is_json_html:
            if _refused(value, label, unchanged, ()):
                continue
            doc.set(fieldname, sanitize_json_html(value, label))
        else:
            if _refused(value, label, unchanged, (None,)):
                continue
            doc.set(
                fieldname, sanitize_markup(value, linkify=fieldtype == "Text Editor")
            )


class MarkupLimitError(frappe.ValidationError):
    """A value too long, or nested too deeply, to parse in bounded time."""


def check_markup_length(value, label=None):
    """Refuse value if it is longer than MAX_MARKUP_LENGTH characters."""
    refusal = _length_refusal(value, label)
    if refusal:
        frappe.throw(refusal, MarkupLimitError)


def check_markup_depth(value, label=None, disallowed_tags=None):
    """Refuse value if sanitize_html, given disallowed_tags, would nest its
    elements more than MAX_MARKUP_DEPTH deep or open more than
    MAX_MARKUP_ELEMENTS (with DROP_MARKUP_DATA, if drop_markup_data would).
    Check the length first: this parses value."""
    refusal = _shape_refusal(value, label, disallowed_tags)
    if refusal:
        frappe.throw(refusal, MarkupLimitError)


def check_markup(value, label=None, parses=(None,)):
    """Refuse value past the length limit, the request's total or the depth and
    element limits (for each check_markup_depth disallowed_tags in parses),
    checked in that order; otherwise count it toward the request's total."""
    _refused(value, label, False, parses)


def _refused(value, label, unchanged, parses, count=True):
    """check_markup, except that an unchanged value past a limit is neither
    refused nor counted: True, so the caller leaves it as stored."""
    refusal = _length_refusal(value, label)
    total = None
    if not refusal and count:
        total, refusal = _request_total(value)
    for parse in parses:
        refusal = refusal or _shape_refusal(value, label, parse)
    if refusal and unchanged:
        return True
    if refusal:
        frappe.throw(refusal, MarkupLimitError)
    if total is not None:
        frappe.flags.markup_checked = total
    return False


def _length_refusal(value, label):
    if len(value) <= MAX_MARKUP_LENGTH:
        return None
    return _(
        "{0} is too long to save ({1} characters; the limit is {2}). Shorten it or attach the content as a file."
    ).format(label or _("This value"), f"{len(value):,}", f"{MAX_MARKUP_LENGTH:,}")


def _request_total(value):
    """The web request's markup total with value counted, and a refusal if that
    is past MAX_REQUEST_MARKUP; nothing outside a request (flags are per request)."""
    if not getattr(frappe.local, "request", None):
        return None, None
    total = (frappe.flags.markup_checked or 0) + len(value)
    if total <= MAX_REQUEST_MARKUP:
        return total, None
    return total, _(
        "This request carries too much formatted text to save at once. Save it in parts."
    )


def _shape_refusal(value, label, disallowed_tags=None):
    depth, elements = _markup_shape(
        value, disallowed_tags, MAX_MARKUP_DEPTH, MAX_MARKUP_ELEMENTS
    )
    if depth > MAX_MARKUP_DEPTH:
        return _(
            "{0} is nested too deeply to save (more than {1} levels of formatting). Simplify its formatting or attach the content as a file."
        ).format(label or _("This value"), MAX_MARKUP_DEPTH)
    if elements > MAX_MARKUP_ELEMENTS:
        return _(
            "{0} has too much formatting to save (more than {1} elements). Simplify its formatting or attach the content as a file."
        ).format(label or _("This value"), f"{MAX_MARKUP_ELEMENTS:,}")
    return None


def _markup_shape(value, disallowed_tags, depth_limit, element_limit):
    """(depth, elements): how deeply sanitize_html(value, disallowed_tags=...)
    nests elements, as open elements while it parses or in the tree it builds,
    and how many it opens (the fragment root not counted in either); with
    DROP_MARKUP_DATA, drop_markup_data's first parses. The parse stops once
    past either limit, which that one then exceeds by one, so it opens at most
    element_limit + 1 elements, at most depth_limit + 1 deep."""
    if disallowed_tags == DROP_MARKUP_DATA:
        plain = _parse_shape(_html5_parser(), value, depth_limit, element_limit)
        if plain[0] > depth_limit or plain[1] > element_limit:
            return plain
        written = serialize_fragment(parse_fragment(value))
        bleached = _parse_shape(
            _bleach_parser(None), written, depth_limit, element_limit
        )
        return max(plain[0], bleached[0]), max(plain[1], bleached[1])
    return _parse_shape(
        _bleach_parser(disallowed_tags), value, depth_limit, element_limit
    )


def _bleach_parser(disallowed_tags):
    """The parser bleach.clean uses, configured as sanitize_html configures it."""
    tags = set(_SANITIZE_TAGS)
    if disallowed_tags == "*":
        tags = set()
    elif disallowed_tags:
        tags.difference_update(disallowed_tags)
    return BleachHTMLParser(
        tags=tags,
        strip=False,
        consume_entities=False,
        namespaceHTMLElements=False,
        tree=_BLEACH_SHAPE_BUILDER,
    )


def _html5_parser():
    """The parser parse_fragment uses."""
    return html5lib.HTMLParser(tree=_HTML5_SHAPE_BUILDER, namespaceHTMLElements=False)


def _parse_shape(parser, value, depth_limit, element_limit):
    # The fragment root is the first open element.
    parser.tree.limits = (depth_limit + 1, element_limit + 1)
    try:
        fragment = parser.parseFragment(value)
    except _TooMuchMarkup:
        fragment = None
    stack = parser.tree.openElements
    deepest = stack.deepest
    if fragment is not None:
        # A tree can nest deeper than the open elements ever did (a <form>
        # leaves them early), and a later parse of it written out opens them all.
        deepest = max(deepest, _tree_depth(fragment))
    return deepest - 1, stack.opened - 1


def _tree_depth(element):
    """How deeply elements nest under element, counting it, without recursion."""
    deepest, stack = 0, [(element, 1)]
    while stack:
        node, depth = stack.pop()
        deepest = max(deepest, depth)
        stack.extend((child, depth + 1) for child in node)
    return deepest


class _TooMuchMarkup(Exception):
    pass


class _ShapeStack(list):
    """A tree builder's open elements, counting how deep they get and how many
    are opened, and stopping the parse once past either limit."""

    def __init__(self, depth_limit, element_limit):
        super().__init__()
        self.depth_limit = depth_limit
        self.element_limit = element_limit
        self.deepest = 0
        self.opened = 0

    def append(self, element):
        super().append(element)
        self._opened()

    def insert(self, index, element):
        super().insert(index, element)
        self._opened()

    def __setitem__(self, index, element):
        super().__setitem__(index, element)
        self._opened()

    def _opened(self):
        self.opened += 1
        self.deepest = max(self.deepest, len(self))
        if self.deepest > self.depth_limit or self.opened > self.element_limit:
            raise _TooMuchMarkup


def _shape_tree_builder(etree_builder):
    """etree_builder, measuring its open elements (_ShapeStack) and skipping
    text, which never shapes the tree and is quadratic for html5lib to append."""

    class ShapeTreeBuilder(etree_builder):
        limits = (float("inf"), float("inf"))

        def reset(self):
            super().reset()
            self.openElements = _ShapeStack(*self.limits)

        def insertText(self, data, parent=None):
            pass

    return ShapeTreeBuilder


_BLEACH_SHAPE_BUILDER = _shape_tree_builder(getTreeBuilder("etree"))
_HTML5_SHAPE_BUILDER = _shape_tree_builder(html5lib.getTreeBuilder("etree"))


def sanitize_markup(value, linkify=False):
    """Frappe's sanitize_html, forced, then drop_markup_data."""
    return drop_markup_data(sanitize_html(value, linkify=linkify, always_sanitize=True))


def drop_markup_data(html):
    """Remove from sanitized HTML what the desk would turn back into markup.

    sanitize_html keeps every data-* attribute and a text's "<" as escaped text,
    and a browser decodes both (dataset, textContent). Frappe's Text Editor
    (Quill) makes a mention of any element with the "mention" class, and writes
    its data-value, data-label or data-denotation-char, or failing those its
    text, into innerHTML. So each data-* attribute whose decoded value holds "<"
    or ">" is dropped, and an element whose decoded text holds one loses the
    "mention" class (it stays as plain text). A real mention, a name, has
    neither.

    Quill also resolves an element by its class names before its tag, so every
    element loses the QUILL_EMBED_CLASSES names, whatever its content. Class
    names are split as Quill splits them (CLASS_SEPARATOR), not as Python does,
    so a name joined by a character only the browser treats as a separator
    is still found.

    The check runs on the tree an HTML5 parser builds, as the browser does:
    character references decoded, and SVG and MathML content parsed as foreign
    content. HTML that needs no change is returned exactly as given. Otherwise
    the changed tree is written out and sanitized again, so bleach writes the
    stored value, and checked again; HTML that still doesn't settle after a few
    passes is stored with every tag escaped.
    """
    if "<" not in html:
        return html
    fragment = parse_fragment(html)
    if not _defuse(fragment):
        return html
    for _attempt in range(3):
        html = sanitize_html(serialize_fragment(fragment), always_sanitize=True)
        fragment = parse_fragment(html)
        if not _defuse(fragment):
            return html
    return sanitize_html(html, always_sanitize=True, disallowed_tags="*")


def parse_fragment(html):
    """html as an HTML5 parser builds it, as an ElementTree fragment."""
    return html5lib.parseFragment(
        html, treebuilder="etree", namespaceHTMLElements=False
    )


def serialize_fragment(fragment):
    """A fragment written as bleach writes HTML."""
    walker = html5lib.getTreeWalker("etree")
    return html5lib.serializer.HTMLSerializer(**_SERIALIZER_OPTIONS).render(
        walker(fragment)
    )


def iter_elements(fragment):
    """Every element under fragment, in any namespace (comments skipped),
    without recursion."""
    stack = list(fragment)
    while stack:
        node = stack.pop()
        if isinstance(node.tag, str):
            yield node
            stack.extend(node)


def _text(element):
    """Every text node under element, as textContent has them (order aside),
    without recursion. Used only by tests, as the oracle for _text_has_markup."""
    parts = [element.text or ""]
    stack = list(element)
    while stack:
        node = stack.pop()
        if isinstance(node.tag, str):
            parts.append(node.text or "")
            stack.extend(node)
        parts.append(node.tail or "")
    return "".join(parts)


def _text_has_markup(fragment):
    """For every element under fragment, whether its text (as _text joins it)
    holds decoded markup: one post-order pass, each text scanned once, without
    recursion. Checking _text per element would rescan nested text, quadratic
    in the nesting depth."""
    flags = {}
    stack = [(node, False) for node in fragment]
    while stack:
        node, visited = stack.pop()
        if not isinstance(node.tag, str):
            continue
        if not visited:
            stack.append((node, True))
            stack.extend((child, False) for child in node)
            continue
        flags[node] = bool(DECODED_MARKUP.search(node.text or "")) or any(
            flags.get(child, False) or DECODED_MARKUP.search(child.tail or "")
            for child in node
        )
    return flags


def _defuse(fragment):
    """Drop decoded markup and Quill embed classes in place (see
    drop_markup_data); True if any."""
    changed = False
    text_has_markup = None
    for element in iter_elements(fragment):
        for name, value in list(element.attrib.items()):
            local = name.rsplit("}", 1)[-1]
            if local.startswith("data-") and DECODED_MARKUP.search(value):
                del element.attrib[name]
                changed = True
        names = CLASS_SEPARATOR.split(element.get("class") or "")
        classes = [name for name in names if name]
        drop = QUILL_EMBED_CLASSES
        if "mention" in classes:
            if text_has_markup is None:
                text_has_markup = _text_has_markup(fragment)
            if text_has_markup[element]:
                drop = drop | {"mention"}
        kept = [name for name in classes if name not in drop]
        if len(kept) != len(classes):
            if kept:
                element.set("class", " ".join(kept))
            else:
                del element.attrib["class"]
            changed = True
    return changed


def sanitize_json_html(value, label=None):
    """Sanitize each string in a JSON value whose strings are HTML.

    Only strings with markup change, and the JSON is written again only if one
    did, so a value without markup is kept exactly as given. A value that isn't
    JSON is sanitized as HTML, as any other field is. JSON nested deeper than
    MAX_JSON_DEPTH is refused rather than stored unchecked, and so is a string
    over a markup limit (check_markup).
    """
    try:
        data = json.loads(value)
    except RecursionError:
        _refuse_nesting()
    except ValueError:
        if not MARKUP.search(value):
            return value
        check_markup(value, label)
        return sanitize_markup(value)
    if _depth(data) > MAX_JSON_DEPTH:
        _refuse_nesting()
    changed = False

    def clean(node):
        nonlocal changed
        if isinstance(node, str):
            if not MARKUP.search(node):
                return node
            check_markup(node, label)
            cleaned = sanitize_markup(node)
            changed = changed or cleaned != node
            return cleaned
        if isinstance(node, list):
            return [clean(item) for item in node]
        if isinstance(node, dict):
            return {key: clean(item) for key, item in node.items()}
        return node

    data = clean(data)
    if not changed:
        return value
    # As the desk's JSON.stringify writes it.
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _depth(data):
    """How deeply lists and dicts nest in data, without recursion."""
    deepest, stack = 0, [(data, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, (list, dict)):
            deepest = max(deepest, depth)
            items = node.values() if isinstance(node, dict) else node
            stack.extend((item, depth + 1) for item in items)
    return deepest


def _refuse_nesting():
    frappe.throw(_("This value is nested too deeply to save"), frappe.ValidationError)


def _stored_text(df, value):
    """Return the text a save stores for value, or None if it stores no text.

    BaseDocument.get_valid_dict, which db_insert and db_update use, refuses a
    list in a non-table field and turns any other non-string value in a Read
    Only field into text with cstr. Elsewhere a dict is refused by the database
    driver, and numbers and None carry no markup, so only these become text.
    """
    if isinstance(value, str):
        return value
    if value is None or isinstance(value, list) or df.get("fieldtype") != "Read Only":
        return None
    return cstr(value)


def check_row_parent(doc, method=None):
    """ "*" before_validate: a child row inserted or saved on its own, which
    runs none of its parent's hooks.

    Frappe checks such a row against the parent it names as saved, and finds
    that parent through the database, which ignores case, accents and trailing
    spaces. So a row naming its parent doctype in another spelling would be
    checked against the real parent while skipping any rule that compares the
    name, and a stored row could be moved off a parent the user can't write
    onto one they can. A parenttype that matches a DocType must now be exactly
    its name, and only a System Manager may move a stored row to another
    parent (Frappe's own forms never move a row).

    Drop this once Frappe checks a row's stored parent, and refuses a parent
    type that isn't the DocType's exact name, when the row is saved on its own.
    """
    if not doc.meta.istable or setting_up():
        return
    check_exact_parenttype(doc)
    stored = stored_row_parent(doc)
    moved = stored and any(
        str(stored[field] or "") != str(doc.get(field) or "") for field in ROW_PARENT
    )
    if moved and "System Manager" not in frappe.get_roles():
        frappe.throw(
            _("Only a System Manager can move a row to another document"),
            frappe.PermissionError,
        )


def check_exact_parenttype(doc):
    """Refuse a child row whose parenttype the database matches to a DocType
    it isn't exactly the name of. A parenttype that names no DocType (such as
    DefaultValue's "__default") has no parent rule to skip, and is left alone."""
    parenttype = doc.get("parenttype")
    if not parenttype:
        return
    resolved = parent_doctype(parenttype)
    if not isinstance(parenttype, str) or (resolved and resolved != parenttype):
        frappe.throw(
            _("A row's parent document type must be the exact name of a DocType"),
            frappe.PermissionError,
        )


def parent_doctype(parenttype):
    """The DocType a parenttype value resolves to as the database matches it
    (ignoring case, accents and trailing spaces), or None."""
    if not parenttype or not isinstance(parenttype, str):
        return None
    return frappe.db.get_value("DocType", parenttype, "name")


def stored_row_parent(doc):
    """A stored child row's ROW_PARENT values as a dict, or None for a new row."""
    if not doc.name:
        return None
    return frappe.db.get_value(doc.doctype, doc.name, list(ROW_PARENT), as_dict=True)
