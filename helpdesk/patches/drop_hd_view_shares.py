import frappe


def execute():
    """Views are shared by making them public, which only managers do. A
    DocShare grants rights the view's permission hook refuses, so drop the
    shares agents could add before that hook."""
    frappe.db.delete("DocShare", {"share_doctype": "HD View"})
