"""Dashboard Charts and Number Cards created only by those whose role may.

Frappe's whitelisted create_dashboard_chart, create_report_chart and
create_number_card insert with ignore_permissions, so any desk user could add
one, though only System Manager and Dashboard Manager have create on either.
Every insert now needs that create right, except while installing, migrating,
patching, syncing fixtures or importing data.

Drop this once those methods check create permission.
"""

import frappe


def check_widget_create(doc, method=None):
    """Dashboard Chart and Number Card before_insert."""
    flags = frappe.flags
    if (
        flags.in_install
        or flags.in_uninstall
        or flags.in_migrate
        or flags.in_patch
        or flags.in_fixtures
        or flags.in_import
    ):
        return
    frappe.has_permission(doc.doctype, "create", throw=True)
