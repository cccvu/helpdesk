import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.extends.setup_flags import setting_up
from helpdesk.test_utils import frappe_flag

SETUP_FLAGS = ("in_install", "in_uninstall", "in_migrate", "in_patch", "in_fixtures")


class TestSettingUp(FrappeTestCase):
    def test_setup_flags(self) -> None:
        self.assertFalse(setting_up())
        self.assertFalse(setting_up(importing=True))
        for flag in SETUP_FLAGS:
            with self.subTest(flag=flag), frappe_flag(flag):
                self.assertTrue(setting_up())
                self.assertTrue(setting_up(importing=True))
            self.assertFalse(frappe.flags.get(flag))

    def test_a_data_import_counts_only_when_asked(self) -> None:
        with frappe_flag("in_import"):
            self.assertFalse(setting_up())
            self.assertTrue(setting_up(importing=True))
