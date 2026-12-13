import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.patches import drop_hd_view_shares as patch
from helpdesk.test_utils import insert_as, make_agent

AGENT = "view_share_agent@example.com"
OTHER_AGENT = "view_share_other@example.com"


class TestDropHDViewShares(FrappeTestCase):
    def test_patch_drops_the_share_and_the_right_it_granted(self):
        make_agent(AGENT, "View Share Agent")
        make_agent(OTHER_AGENT, "View Share Other")
        view = insert_as(
            AGENT,
            {
                "doctype": "HD View",
                "dt": "HD Ticket",
                "type": "list",
                "label": "Shared",
                "route_name": "TicketsAgent",
            },
        )["name"]
        frappe.share.add_docshare(
            "HD View",
            view,
            user=OTHER_AGENT,
            write=1,
            flags={"ignore_share_permission": True},
        )
        self.assertTrue(
            frappe.has_permission("HD View", "write", doc=view, user=OTHER_AGENT)
        )

        patch.execute()

        self.assertFalse(frappe.db.exists("DocShare", {"share_doctype": "HD View"}))
        self.assertFalse(
            frappe.has_permission("HD View", "write", doc=view, user=OTHER_AGENT)
        )
