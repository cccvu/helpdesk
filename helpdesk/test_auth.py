from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.auth import authenticate
from helpdesk.test_utils import create_user


class TestAuthenticate(FrappeTestCase):
    def setUp(self):
        self.portal_user = create_user("portal.caller@example.com").name
        frappe.db.set_value("User", self.portal_user, "user_type", "Website User")
        conf = frappe.local.conf
        had, before = "block_endpoints" in conf, conf.get("block_endpoints")
        conf.block_endpoints = 1
        self.addCleanup(
            lambda: conf.update(block_endpoints=before)
            if had
            else conf.pop("block_endpoints", None)
        )
        self.addCleanup(frappe.set_user, "Administrator")

    def call(self, user, **form):
        frappe.set_user(user)
        frappe.local.form_dict = frappe._dict(cmd="run_doc_method", **form)
        authenticate()

    def test_a_portal_user_cant_run_a_method_on_a_client_built_document(self):
        with self.assertRaises(frappe.PermissionError):
            self.call(self.portal_user, docs='{"doctype": "HD Ticket", "name": "1"}')

    def test_a_portal_user_can_run_a_method_by_doctype_and_name(self):
        self.call(self.portal_user, dt="HD Ticket", dn="1")

    def test_a_system_user_can_still_send_a_document(self):
        self.call("Administrator", docs='{"doctype": "HD Ticket", "name": "1"}')

    def test_a_portal_user_cant_call_the_email_composer(self):
        """Portal replies go through the ticket's own method, not email.make."""
        frappe.set_user(self.portal_user)
        frappe.local.form_dict = frappe._dict(
            cmd="frappe.core.doctype.communication.email.make"
        )
        with self.assertRaises(frappe.PermissionError):
            authenticate()
        frappe.local.form_dict = frappe._dict(
            cmd="run_doc_method", dt="HD Ticket", dn="1"
        )
        authenticate()

    def method_call(self, user, method, **form):
        """Request /api/method/<method> as `user`, with `form` as the form."""
        frappe.set_user(user)
        frappe.local.form_dict = frappe._dict(form)
        previous = getattr(frappe.local, "request", None)
        frappe.local.request = frappe._dict(path=f"/api/method/{method}")
        try:
            authenticate()
        finally:
            frappe.local.request = previous

    def assertRefused(self, user, method, **form):
        with self.assertRaises(frappe.PermissionError) as raised:
            self.method_call(user, method, **form)
        self.assertIn("Access not allowed for this URL", str(raised.exception))

    def test_portal_user_cannot_call_a_function_bound_from_another_app(self):
        """Frappe runs whatever a dotted path names, so a helpdesk path to a
        function a helpdesk module imports from Frappe is Frappe's function."""
        for method in (
            "helpdesk.helpdesk.doctype.hd_agent.test_hd_agent.share_add",
            "helpdesk.api.tags.add_tag",
        ):
            with self.subTest(method=method):
                self.assertRefused(self.portal_user, method)

    def test_portal_user_calls_a_helpdesk_method(self):
        self.method_call(self.portal_user, "helpdesk.api.auth.get_user")

    def test_portal_user_cannot_pass_a_bound_cmd_with_a_helpdesk_url(self):
        self.assertRefused(
            self.portal_user,
            "helpdesk.api.auth.get_user",
            cmd="helpdesk.api.tags.add_tag",
        )

    def test_portal_user_cannot_pass_a_helpdesk_cmd_with_another_url(self):
        """Frappe versions differ in which of the two they run."""
        self.assertRefused(
            self.portal_user,
            "frappe.client.get_list",
            cmd="helpdesk.api.auth.get_user",
        )

    def test_portal_user_with_a_non_text_cmd_is_refused(self):
        for cmd in (1, ["helpdesk.api.auth.get_user"], {"a": 1}):
            with self.subTest(cmd=cmd):
                self.assertRefused(
                    self.portal_user, "helpdesk.api.auth.get_user", cmd=cmd
                )

    def test_portal_user_is_judged_on_the_overriding_function(self):
        with mock.patch(
            "frappe.override_whitelisted_method",
            return_value="frappe.client.get_list",
        ):
            self.assertRefused(self.portal_user, "helpdesk.api.auth.get_user")

    def test_portal_user_cannot_call_an_unknown_helpdesk_path(self):
        for method in (
            "helpdesk.api.auth.no_such_method",
            "helpdesk.no_such_module.method",
            "helpdesk.api",
        ):
            with self.subTest(method=method):
                self.assertRefused(self.portal_user, method)

    def test_portal_user_calls_only_telephonys_own_functions(self):
        """The telephony app may be absent, so stand in for it."""
        method = "telephony.api.stand_in"
        installed = [*frappe.get_installed_apps(), "telephony"]
        for module, allowed in (("telephony.api", True), ("frappe.share", False)):
            with (
                self.subTest(module=module),
                mock.patch("frappe.get_installed_apps", return_value=installed),
                mock.patch("frappe.override_whitelisted_method", lambda m: m),
                mock.patch(
                    "frappe.get_attr", return_value=mock.Mock(__module__=module)
                ),
            ):
                if allowed:
                    self.method_call(self.portal_user, method)
                else:
                    self.assertRefused(self.portal_user, method)

    def test_administrator_calls_a_function_bound_from_another_app(self):
        self.method_call("Administrator", "helpdesk.api.tags.add_tag")
