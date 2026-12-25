import json
import re

import frappe
import html5lib
from frappe import _
from frappe.utils import cstr
from frappe.utils.html_utils import sanitize_html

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
# The hook still drops decoded markup from them (drop_markup_data).
CONTROLLER_SANITIZED_FIELDS = {("Comment", "content")}

# Deeper JSON in a JSON_HTML_FIELDS value is refused rather than walked: real
# values nest a few levels (a workspace block's data), and a depth near the
# recursion limit would otherwise escape the check.
MAX_JSON_DEPTH = 32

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
    _sanitize_doc(doc)
    for child in doc.get_all_children():
        _sanitize_doc(child)


def _sanitize_doc(doc):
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
        if (doc.doctype, fieldname) in CONTROLLER_SANITIZED_FIELDS:
            doc.set(fieldname, drop_markup_data(value))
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
            doc.set(fieldname, sanitize_json_html(value))
        else:
            doc.set(
                fieldname, sanitize_markup(value, linkify=fieldtype == "Text Editor")
            )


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
    without recursion."""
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


def sanitize_json_html(value):
    """Sanitize each string in a JSON value whose strings are HTML.

    Only strings with markup change, and the JSON is written again only if one
    did, so a value without markup is kept exactly as given. A value that isn't
    JSON is sanitized as HTML, as any other field is. JSON nested deeper than
    MAX_JSON_DEPTH is refused rather than stored unchecked.
    """
    try:
        data = json.loads(value)
    except RecursionError:
        _refuse_nesting()
    except ValueError:
        return sanitize_markup(value) if MARKUP.search(value) else value
    if _depth(data) > MAX_JSON_DEPTH:
        _refuse_nesting()
    changed = False

    def clean(node):
        nonlocal changed
        if isinstance(node, str):
            if not MARKUP.search(node):
                return node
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
