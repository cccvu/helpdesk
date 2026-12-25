import frappe


@frappe.whitelist()
def duplicate_page(page_name: str, new_page: str):
    """Frappe's duplicate_page, but only of a page the user may read: Frappe's
    copies any page by name, another user's private one included, and inserts
    the copy with ignore_permissions. Drop this once Frappe checks the source."""
    # Imported here: a whitelisted function bound at module level would be
    # callable as a method of this module too, without the check.
    from frappe.desk.doctype.workspace.workspace import (
        duplicate_page as frappe_duplicate_page,
    )

    frappe.has_permission("Workspace", "read", doc=page_name, throw=True)
    return frappe_duplicate_page(page_name, new_page)
