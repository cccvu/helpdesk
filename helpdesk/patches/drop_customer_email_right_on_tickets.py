import frappe

DOCTYPE = "HD Ticket"
ROLES = ("HD Customer", "HD Customer Manager")


def execute():
    """Customers reply through the portal, not Frappe's email composer. Every
    HD Settings save copies HD Ticket's DocPerms into Custom DocPerms, which
    then override the DocType's rows, so drop the right there too."""
    names = frappe.get_all(
        "Custom DocPerm",
        filters={"parent": DOCTYPE, "role": ["in", ROLES], "email": 1},
        pluck="name",
    )
    for name in names:
        frappe.db.set_value("Custom DocPerm", name, "email", 0)
    if names:
        frappe.clear_cache(doctype=DOCTYPE)
