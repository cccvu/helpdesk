"""Dashboard Charts and Number Cards created only by those whose role may.

Frappe's whitelisted create_dashboard_chart, create_report_chart and
create_number_card insert with ignore_permissions, so any desk user could add
one, though only System Manager and Dashboard Manager have create on either.
Every insert now needs that create right, except while installing, migrating,
patching, syncing fixtures or importing data.

Drop this once those methods check create permission.
"""

import frappe
from frappe import _

from helpdesk.extends.setup_flags import setting_up


def check_widget_create(doc, method=None):
    """Dashboard Chart and Number Card before_insert."""
    # A data import inserts without ignore_permissions, so Frappe checks
    # create itself; module and dashboard syncs set in_import too.
    if setting_up(importing=True):
        return
    if not frappe.has_permission(doc.doctype, "create"):
        frappe.throw(
            _("Only a role that may create a {0} can add one").format(_(doc.doctype)),
            frappe.PermissionError,
        )
