from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.extends.user_invitation import keep_redirect_on_site

SITE = "https://helpdesk.example"

ON_SITE = [
    "/helpdesk",
    "/helpdesk/tickets/42?tab=activity#c1",
    "/helpdesk/kb/a.b-c%20d",
    "/app/hd-ticket",
    "//x",
]

OFF_SITE = [
    "https://evil.example",
    "/https://evil.example",
    "/HTTPS://evil.example",
    "///evil.example",
    "/ //evil.example",
    "/\t//evil.example",
    "/http:evil.example",
    "javascript:alert(1)",
]


INVITEE = "redirect-invitee@example.com"
STORED_OFF_SITE = ["https://evil.example", "/https://evil.example", "///evil.example"]


def make_invitation(redirect_to_path, app_name="helpdesk"):
    # never inserted, so no invitation mail is sent
    return frappe.get_doc(
        {
            "doctype": "User Invitation",
            "app_name": app_name,
            "email": INVITEE,
            "roles": [{"role": "Agent"}],
            "redirect_to_path": redirect_to_path,
        }
    )


class TestKeepRedirectOnSite(FrappeTestCase):
    def setUp(self) -> None:
        # get_url() builds the site URL from these, so the decisions don't
        # depend on the test site's scheme or port
        conf = {"host_name": SITE, "webserver_port": None, "http_port": None}
        patcher = patch.dict(frappe.local.conf, conf)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_keeps_on_site_paths(self) -> None:
        for value in ON_SITE:
            with self.subTest(value=value):
                doc = make_invitation(value)
                keep_redirect_on_site(doc)
                self.assertEqual(doc.redirect_to_path, value)

    def test_normalizes_off_site_redirects(self) -> None:
        for value in OFF_SITE:
            with self.subTest(value=value):
                doc = make_invitation(value)
                # the redirect accept_invitation would send without the hook
                self.assertEqual(frappe.utils.get_url(), SITE)
                self.assertFalse(
                    frappe.utils.get_url(doc.get_redirect_to_path()).startswith(
                        SITE + "/"
                    )
                )
                keep_redirect_on_site(doc)
                self.assertEqual(doc.redirect_to_path, "/helpdesk")

    def test_normalizes_a_redirect_get_url_cannot_parse(self) -> None:
        doc = make_invitation("///[evil.example")
        with self.assertRaises(ValueError):
            frappe.utils.get_url(doc.get_redirect_to_path())
        keep_redirect_on_site(doc)
        self.assertEqual(doc.redirect_to_path, "/helpdesk")

    def test_fills_a_missing_redirect(self) -> None:
        for value in ("", None):
            with self.subTest(value=value):
                doc = make_invitation(value)
                keep_redirect_on_site(doc)
                self.assertEqual(doc.redirect_to_path, "/helpdesk")

    def test_leaves_other_apps_alone(self) -> None:
        doc = make_invitation("https://evil.example", app_name="frappe")
        keep_redirect_on_site(doc)
        self.assertEqual(doc.redirect_to_path, "https://evil.example")

    def test_runs_on_validate(self) -> None:
        doc = make_invitation("https://evil.example")
        doc.run_method("validate")
        self.assertEqual(doc.redirect_to_path, "/helpdesk")

    def stored_pending_invitation(self, redirect_to_path):
        """A pending invitation whose redirect was stored before the hook ran."""
        frappe.set_user("Administrator")
        for name in frappe.get_all("User Invitation", {"email": INVITEE}, pluck="name"):
            frappe.delete_doc("User Invitation", name, force=True)
        name = make_invitation("/helpdesk").insert().name
        frappe.db.set_value(
            "User Invitation", name, "redirect_to_path", redirect_to_path
        )
        invitation = frappe.get_doc("User Invitation", name)
        self.assertEqual(invitation.redirect_to_path, redirect_to_path)
        return invitation

    def test_expire_normalizes_a_stored_off_site_redirect(self) -> None:
        for value in STORED_OFF_SITE:
            with self.subTest(value=value):
                invitation = self.stored_pending_invitation(value)
                invitation.expire()
                stored = frappe.db.get_value(
                    "User Invitation",
                    invitation.name,
                    ["status", "redirect_to_path"],
                    as_dict=True,
                )
                self.assertEqual(stored.status, "Expired")
                self.assertEqual(stored.redirect_to_path, "/helpdesk")

    def test_cancel_invite_normalizes_a_stored_off_site_redirect(self) -> None:
        for value in STORED_OFF_SITE:
            with self.subTest(value=value):
                invitation = self.stored_pending_invitation(value)
                self.assertTrue(invitation.cancel_invite())
                stored = frappe.db.get_value(
                    "User Invitation",
                    invitation.name,
                    ["status", "redirect_to_path"],
                    as_dict=True,
                )
                self.assertEqual(stored.status, "Cancelled")
                self.assertEqual(stored.redirect_to_path, "/helpdesk")
