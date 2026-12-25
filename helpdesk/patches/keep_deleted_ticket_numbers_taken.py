import frappe

from helpdesk.helpdesk.doctype.hd_ticket.hd_ticket import (
    MAX_TICKET_NUMBER,
    get_ticket_series_prefix,
    keep_ticket_number_taken,
)

# (doctype, doctype field, name field) for each table that names a ticket: the
# tickets, deleted tickets and the rows frappe.model.delete_doc.delete_dynamic_links
# cleans up after a delete commits.
TICKET_REFERENCES = (
    ("HD Ticket", None, "name"),
    ("Deleted Document", "deleted_doctype", "deleted_name"),
    ("Submission Queue", "ref_doctype", "ref_docname"),
    ("ToDo", "reference_type", "reference_name"),
    ("Email Unsubscribe", "reference_doctype", "reference_name"),
    ("DocShare", "share_doctype", "share_name"),
    ("Version", "ref_doctype", "docname"),
    ("Comment", "reference_doctype", "reference_name"),
    ("View Log", "reference_doctype", "reference_name"),
    ("Document Follow", "ref_doctype", "ref_docname"),
    ("Notification Log", "document_type", "document_name"),
    ("Communication Link", "link_doctype", "link_name"),
    ("Communication", "reference_doctype", "reference_name"),
    ("Activity Log", "reference_doctype", "reference_name"),
    ("Activity Log", "timeline_doctype", "timeline_name"),
)


def execute():
    """Move the ticket series past every number a ticket ever had, so a new
    ticket never reuses a deleted ticket's number (issue 381)."""
    prefix = get_ticket_series_prefix()
    if prefix is None:
        return
    numbers = [
        get_highest_number(prefix, *reference) for reference in TICKET_REFERENCES
    ]
    highest = max((n for n in numbers if n), default=None)
    if highest:
        keep_ticket_number_taken(highest)


def get_highest_number(prefix: str, doctype: str, doctype_field, name_field):
    if not frappe.db.table_exists(doctype) or not all(
        frappe.db.has_column(doctype, field)
        for field in (doctype_field, name_field)
        if field
    ):
        return None
    condition = f"`{doctype_field}` = 'HD Ticket' AND " if doctype_field else ""
    result = frappe.db.sql(
        f"""
        SELECT MAX(CAST(SUBSTRING(`{name_field}`, %(start)s) AS UNSIGNED))
        FROM `tab{doctype}`
        WHERE {condition}LEFT(`{name_field}`, %(length)s) = %(prefix)s
        AND SUBSTRING(`{name_field}`, %(start)s) REGEXP '^[0-9]{{1,10}}$'
        AND CAST(SUBSTRING(`{name_field}`, %(start)s) AS UNSIGNED) <= %(max)s
        """,  # nosec: identifiers come from TICKET_REFERENCES
        {
            "prefix": prefix,
            "length": len(prefix),
            "start": len(prefix) + 1,
            "max": MAX_TICKET_NUMBER,
        },
    )
    return result[0][0] if result else None
