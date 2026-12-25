"""Tag and Kanban column names that can't break out of /app's HTML attributes.

Frappe v15's desk writes tag names (the list view's tags, the Tag formatter,
the sidebar's tag stats) and Kanban Board column names (the column header)
into HTML attributes without escaping them. A double quote closes the
attribute, and a character reference such as "&lt;" turns into markup when the
desk reads the attribute back and renders it again. The save-time sanitizer
(helpdesk.extends.document) acts only on markup, so it never sees either.

These two are free-form labels nothing legitimate writes those characters in,
so a new or changed one is refused here; stored values are left alone (the
desk escaping shim neutralizes them where they render). The options of a
Select field a board groups by become column names, so they get the column
rule too. Record names and user names get no such rule.

Drop the tag rules once the pinned Frappe escapes tags in /app (upstream
frappe#46726; its version-15 backport frappe#47326 is open), and the Kanban
column and Select option rules once it escapes a Kanban column's name (not
fixed upstream).
"""

import html

import frappe
from frappe import _

UNSAFE_LABEL_CHARS = '"<>'


def is_safe_label(value: str, allow_comma: bool = True) -> bool:
    """Whether value is free of double quotes, "<" and ">" (and commas, unless
    allow_comma), both as typed and once a browser decodes its character
    references ("&lt;", "&#34;", "&QUOT;", legacy "&lt"), and decodes to
    itself after one more pass, so "&amp;lt;" is refused too. Ampersands that
    decode to nothing unsafe ("R&D", "&amp;", "Fees&times") are fine. An empty
    or non-string value is safe: the caller decides what it means."""
    if not isinstance(value, str) or not value:
        return True
    unsafe = UNSAFE_LABEL_CHARS if allow_comma else UNSAFE_LABEL_CHARS + ","
    decoded = html.unescape(value)
    if any(char in unsafe for char in value) or any(char in unsafe for char in decoded):
        return False
    return html.unescape(decoded) == decoded


def check_tag(doc, method=None):
    """Tag before_validate: a new Tag's name. A save can't change the name
    (a rename can: check_tag_rename), so a legacy Tag can still be edited."""
    if _checked() and doc.is_new() and not is_safe_label(doc.name, allow_comma=False):
        _refuse(tag=True)


def check_tag_rename(doc, method=None, old=None, new=None, merge=False):
    """Tag before_rename: the new name. Frappe calls it as
    (doc, method, old, new, merge)."""
    if _checked() and not is_safe_label(new, allow_comma=False):
        _refuse(tag=True)


def check_tag_link(doc, method=None):
    """Tag Link before_validate: the tag a document is given.

    Frappe's add_tag, add_tags and Helpdesk's update_tags write _user_tags
    with frappe.db.set_value (no document hooks), then insert a Tag Link for
    each newly attached tag in the same transaction, even when the Tag already
    exists (a legacy one stored before this rule). Refusing the link fails the
    request, and the transaction is rolled back with it.
    """
    if not _checked() or is_safe_label(doc.tag, allow_comma=False):
        return
    if doc.is_new() or frappe.db.get_value("Tag Link", doc.name, "tag") != doc.tag:
        _refuse(tag=True)


def check_user_tags(doc, method=None):
    """ "*" before_validate: a new or changed _user_tags value, on a doctype
    whose _user_tags is a real field (Communication), so a document save could
    set it. Each comma-separated piece is a tag; pieces already stored are
    not checked again."""
    if not _checked() or not doc.meta.get_field("_user_tags"):
        return
    value = doc.get("_user_tags")
    if not isinstance(value, str):
        return
    unsafe = {piece for piece in _pieces(value) if not is_safe_label(piece)}
    if not unsafe:
        return
    if not doc.is_new():
        unsafe -= set(_pieces(frappe.db.get_value(doc.doctype, doc.name, "_user_tags")))
    if unsafe:
        _refuse(tag=True)


def check_kanban_columns(doc, method=None):
    """Kanban Board before_validate: each column name the board didn't have.

    Compared by name with the stored board, not by row: update_column_order
    rebuilds every column as a new row. A legacy column stored before this
    rule is never refused, so card moves (update_order, which saves the whole
    board) keep working on such a board. The names are checked first, so a
    board with only safe names costs no query.
    """
    if not _checked():
        return
    unsafe = {
        column.get("column_name")
        for column in doc.get("columns") or []
        if not is_safe_label(column.get("column_name"))
    }
    if not unsafe:
        return
    if not doc.is_new():
        unsafe -= set(
            frappe.get_all(
                "Kanban Board Column",
                filters={"parent": doc.name, "parenttype": "Kanban Board"},
                pluck="column_name",
            )
        )
    if unsafe:
        _refuse(tag=False)


def check_kanban_column(doc, method=None):
    """Kanban Board Column before_validate: a row saved on its own, not
    through its board (whose save runs no child hooks). An unchanged legacy
    name is kept, as check_kanban_columns does."""
    if not _checked() or is_safe_label(doc.get("column_name")):
        return
    if (
        doc.is_new()
        or frappe.db.get_value("Kanban Board Column", doc.name, "column_name")
        != doc.column_name
    ):
        _refuse(tag=False)


def check_select_options(doc, method=None):
    """Property Setter and Custom Field before_validate: the options of a
    Select field a Kanban Board groups by.

    Each option becomes a column (quick_kanban_board), and the board's "add
    column" saves the option through Customize Form before the column, so a
    refused column would otherwise leave its option behind. Every option is
    checked, a stored one too; other fields are not restricted.
    """
    if not _checked():
        return
    if doc.doctype == "Property Setter":
        if doc.get("property") != "options" or not doc.get("field_name"):
            return
        doctype, fieldname, options = doc.doc_type, doc.field_name, doc.value
    else:
        if doc.get("fieldtype") != "Select":
            return
        doctype, fieldname, options = doc.dt, doc.fieldname, doc.options
    if not isinstance(options, str) or all(
        is_safe_label(option) for option in options.split("\n")
    ):
        return
    if frappe.db.exists(
        "Kanban Board", {"reference_doctype": doctype, "field_name": fieldname}
    ):
        _refuse(tag=False)


def _pieces(value):
    return [piece for piece in (value or "").split(",") if piece]


def _checked():
    flags = frappe.flags
    return not (
        flags.in_install or flags.in_migrate or flags.in_patch or flags.in_fixtures
    )


def _refuse(tag):
    # Never echo the value: /app renders msgprint as HTML
    if tag:
        message = _(
            "A tag can't contain commas, double quotes, < or >, typed or encoded"
        )
    else:
        message = _(
            "A Kanban column name, or an option of the field a board groups by, can't contain double quotes, < or >, typed or encoded"
        )
    frappe.throw(message, frappe.ValidationError)
