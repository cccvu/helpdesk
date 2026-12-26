from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils.change_log import get_source_url

from helpdesk.sidebar_links import (
    SIDEBAR_LINKS_CACHE_PREFIX,
    SIDEBAR_LINKS_CONF_KEY,
    SIDEBAR_LINKS_ERROR_TITLE,
    get_sidebar_links,
)
from helpdesk.test_utils import create_agent, create_user, make_agent_manager
from helpdesk.www.helpdesk.index import get_site_boot


class TestSiteBoot(FrappeTestCase):
    def setUp(self) -> None:
        frappe.set_user("Administrator")
        frappe.db.set_single_value("HD Settings", "brand_name", "")
        frappe.db.set_single_value("HD Settings", "favicon", "")
        frappe.db.set_single_value("Website Settings", "favicon", "")
        frappe.db.set_single_value("System Settings", "disable_user_pass_login", 0)

    def tearDown(self) -> None:
        frappe.db.rollback()

    def test_unbranded_site_keeps_upstream_defaults(self):
        boot = get_site_boot()
        self.assertFalse(boot["brand_name"])
        self.assertFalse(boot["favicon"])
        self.assertEqual(boot["disable_user_pass_login"], 0)

    def test_brand_name_and_favicon_come_from_hd_settings(self):
        frappe.db.set_single_value("HD Settings", "brand_name", "Acme Support")
        frappe.db.set_single_value("HD Settings", "favicon", "/files/acme.png")
        frappe.db.set_single_value("Website Settings", "favicon", "/files/website.png")
        boot = get_site_boot()
        self.assertEqual(boot["brand_name"], "Acme Support")
        self.assertEqual(boot["favicon"], "/files/acme.png")

    def test_favicon_falls_back_to_website_settings(self):
        frappe.db.set_single_value("Website Settings", "favicon", "/files/website.png")
        self.assertEqual(get_site_boot()["favicon"], "/files/website.png")

    def test_password_login_setting_is_exposed(self):
        frappe.db.set_single_value("System Settings", "disable_user_pass_login", 1)
        self.assertEqual(get_site_boot()["disable_user_pass_login"], 1)

    def test_source_url_is_the_app_repository(self):
        self.assertEqual(get_site_boot()["source_url"], get_source_url("helpdesk"))


# Readable by System Manager and Agent Manager, not by Agent (its DocType JSON).
LINK_DOCTYPE = "HD Service Level Agreement"
GOOD_ENTRY = {"label": "Service levels", "doctype": LINK_DOCTYPE, "icon": "plug"}
GOOD_LINK = {
    "label": "Service levels",
    "route": "/app/hd-service-level-agreement",
    "icon": "plug",
}


class TestSidebarLinks(FrappeTestCase):
    def setUp(self) -> None:
        frappe.set_user("Administrator")
        frappe.cache().delete_keys(SIDEBAR_LINKS_CACHE_PREFIX)
        self.started = frappe.utils.now_datetime()
        self.system_manager = create_user("sidebar-links-sm@example.com").name
        frappe.get_doc("User", self.system_manager).add_roles("System Manager")
        self.agent_manager = make_agent_manager("sidebar-links-am@example.com")
        self.agent = create_agent("sidebar-links-agent@example.com").name
        self.website_user = create_user("sidebar-links-web@example.com").name

    def tearDown(self) -> None:
        frappe.set_user("Administrator")
        frappe.cache().delete_keys(SIDEBAR_LINKS_CACHE_PREFIX)
        frappe.db.rollback()
        # Error Log is MyISAM on MariaDB: the rollback keeps its rows.
        frappe.db.delete(
            "Error Log",
            {"method": SIDEBAR_LINKS_ERROR_TITLE, "creation": (">=", self.started)},
        )

    def links_as(self, user, value):
        conf = {SIDEBAR_LINKS_CONF_KEY: value} if value is not None else {}
        with patch.dict(frappe.conf, conf):
            if value is None:
                frappe.conf.pop(SIDEBAR_LINKS_CONF_KEY, None)
            frappe.set_user(user)
            try:
                return get_sidebar_links()
            finally:
                frappe.set_user("Administrator")

    def error_logs(self):
        return frappe.db.count("Error Log", {"method": SIDEBAR_LINKS_ERROR_TITLE})

    def test_system_and_agent_managers_get_the_link(self):
        for user in (self.system_manager, self.agent_manager):
            with self.subTest(user=user):
                self.assertEqual(self.links_as(user, [GOOD_ENTRY]), [GOOD_LINK])

    def test_agents_website_users_and_guests_get_nothing_quietly(self):
        self.assertEqual(
            frappe.db.get_value("User", self.website_user, "user_type"),
            "Website User",
        )
        before = self.error_logs()
        for user in (self.agent, self.website_user, "Guest"):
            with self.subTest(user=user):
                self.assertEqual(self.links_as(user, [GOOD_ENTRY]), [])
        self.assertEqual(self.error_logs(), before)

    def test_website_users_get_nothing_even_with_read(self):
        with patch("frappe.has_permission", return_value=True):
            self.assertEqual(self.links_as(self.website_user, [GOOD_ENTRY]), [])

    def test_unset_or_empty_key_is_quiet(self):
        before = self.error_logs()
        for value in (None, [], ""):
            with self.subTest(value=value):
                self.assertEqual(self.links_as(self.system_manager, value), [])
        self.assertEqual(self.error_logs(), before)

    def test_icon_defaults_when_omitted(self):
        entry = {"label": "Service levels", "doctype": LINK_DOCTYPE}
        links = self.links_as(self.system_manager, [entry])
        self.assertEqual(links, [{**GOOD_LINK, "icon": "link"}])

    def test_each_bad_entry_is_skipped_and_logged_once(self):
        bad_entries = {
            "unknown doctype": {"label": "Nope", "doctype": "No Such DocType"},
            "not an object": "Service levels",
            "missing label": {"doctype": LINK_DOCTYPE},
            "blank label": {"label": "  ", "doctype": LINK_DOCTYPE},
            "label over 40": {"label": "x" * 41, "doctype": LINK_DOCTYPE},
            "bad icon": {**GOOD_ENTRY, "icon": "Plug!"},
            "icon with newline": {**GOOD_ENTRY, "icon": "plug\n"},
            "doctype not a string": {"label": "Nope", "doctype": ["User"]},
            "child table": {"label": "Roles", "doctype": "Has Role"},
        }
        for case, bad in bad_entries.items():
            with self.subTest(case=case):
                # Some cases share a reason, so one would rate-limit the next.
                frappe.cache().delete_keys(SIDEBAR_LINKS_CACHE_PREFIX)
                before = self.error_logs()
                links = self.links_as(self.system_manager, [bad, GOOD_ENTRY])
                self.assertEqual(links, [GOOD_LINK])
                self.assertEqual(self.error_logs(), before + 1)

    def test_a_child_table_is_skipped_and_logged(self):
        self.assertTrue(frappe.get_meta("Has Role").istable)
        bad = {"label": "Roles", "doctype": "Has Role"}
        before = self.error_logs()
        links = self.links_as(self.system_manager, [bad, GOOD_ENTRY])
        self.assertEqual(links, [GOOD_LINK])
        self.assertEqual(self.error_logs(), before + 1)
        log = frappe.get_last_doc("Error Log", {"method": SIDEBAR_LINKS_ERROR_TITLE})
        self.assertIn("entry 0: doctype is a child table", log.error)

    def test_an_unknown_doctype_adds_no_message_to_the_response(self):
        bad = {"label": "Nope", "doctype": "No Such DocType"}
        frappe.clear_messages()
        self.assertEqual(
            self.links_as(self.system_manager, [bad, GOOD_ENTRY]), [GOOD_LINK]
        )
        self.assertEqual(frappe.local.message_log, [])

    def test_exactly_ten_entries_are_kept_quietly(self):
        entries = [{**GOOD_ENTRY, "label": f"Link {i}"} for i in range(10)]
        before = self.error_logs()
        links = self.links_as(self.system_manager, entries)
        self.assertEqual(len(links), 10)
        self.assertEqual(self.error_logs(), before)

    def test_labels_are_trimmed_and_may_have_40_characters(self):
        for label in ("x" * 40, "  " + "x" * 40 + "  ", "  Service levels "):
            with self.subTest(label=label):
                entry = {**GOOD_ENTRY, "label": label}
                links = self.links_as(self.system_manager, [entry])
                self.assertEqual(links, [{**GOOD_LINK, "label": label.strip()}])

    def test_two_bad_entries_in_one_call_are_each_logged_once(self):
        bad = [
            {"label": "Nope", "doctype": "No Such DocType"},
            {"label": "x" * 41, "doctype": LINK_DOCTYPE},
        ]
        before = self.error_logs()
        for _ in range(2):
            links = self.links_as(self.system_manager, [*bad, GOOD_ENTRY])
            self.assertEqual(links, [GOOD_LINK])
        self.assertEqual(self.error_logs(), before + 2)

    def test_a_value_that_is_not_a_list_is_logged(self):
        before = self.error_logs()
        self.assertEqual(self.links_as(self.system_manager, "not a list"), [])
        self.assertEqual(self.error_logs(), before + 1)

    def test_more_than_ten_entries_keeps_the_first_ten_and_logs_once(self):
        entries = [{**GOOD_ENTRY, "label": f"Link {i}"} for i in range(11)]
        before = self.error_logs()
        links = self.links_as(self.system_manager, entries)
        self.assertEqual(
            [link["label"] for link in links], [f"Link {i}" for i in range(10)]
        )
        self.assertEqual(self.error_logs(), before + 1)

    def test_a_repeated_error_is_logged_once_an_hour(self):
        bad = [{"label": "Nope", "doctype": "No Such DocType"}]
        before = self.error_logs()
        self.links_as(self.system_manager, bad)
        self.links_as(self.agent_manager, bad)
        self.assertEqual(self.error_logs(), before + 1)
        cache = frappe.cache()
        keys = cache.get_keys(SIDEBAR_LINKS_CACHE_PREFIX)
        self.assertEqual(len(keys), 1)
        self.assertTrue(0 < cache.ttl(keys[0]) <= 3600)

    def test_an_unexpected_error_returns_nothing_and_is_logged_once(self):
        before = self.error_logs()
        with patch("frappe.has_permission", side_effect=RuntimeError("boom")):
            self.assertEqual(self.links_as(self.system_manager, [GOOD_ENTRY]), [])
            self.assertEqual(self.links_as(self.system_manager, [GOOD_ENTRY]), [])
        self.assertEqual(self.error_logs(), before + 1)
        log = frappe.get_last_doc("Error Log", {"method": SIDEBAR_LINKS_ERROR_TITLE})
        self.assertIn("RuntimeError: boom", log.error)

    def test_unexpected_errors_are_limited_by_type_not_message(self):
        messages = iter(["first", "second"])

        def fail(*args, **kwargs):
            raise RuntimeError(next(messages, "later"))

        before = self.error_logs()
        with patch("frappe.has_permission", side_effect=fail):
            self.links_as(self.system_manager, [GOOD_ENTRY])
            self.links_as(self.system_manager, [GOOD_ENTRY])
        self.assertEqual(self.error_logs(), before + 1)
        with patch("frappe.has_permission", side_effect=ValueError("other")):
            self.links_as(self.system_manager, [GOOD_ENTRY])
        self.assertEqual(self.error_logs(), before + 2)

    def test_a_failing_error_log_still_renders_the_links(self):
        bad = {"label": "Nope", "doctype": "No Such DocType"}
        with patch("frappe.log_error", side_effect=RuntimeError("db down")):
            links = self.links_as(self.system_manager, [bad, GOOD_ENTRY])
        self.assertEqual(links, [GOOD_LINK])
