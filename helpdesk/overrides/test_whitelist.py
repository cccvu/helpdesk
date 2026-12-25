import importlib
import inspect
import pkgutil

import frappe
from frappe.tests.utils import FrappeTestCase

import helpdesk.overrides


class TestOverridesBindNoWhitelistedFunction(FrappeTestCase):
    """Frappe allows a whitelisted function under any module path it is bound
    to, so an override module that binds the function it wraps at module level
    exposes it, unchecked, as a method of the override module."""

    def test_no_override_module_binds_a_whitelisted_function_of_another(self):
        bound = []
        for info in pkgutil.iter_modules(helpdesk.overrides.__path__):
            name = f"{helpdesk.overrides.__name__}.{info.name}"
            module = importlib.import_module(name)
            for attr, value in vars(module).items():
                if (
                    inspect.isfunction(value)
                    and value in frappe.whitelisted
                    and value.__module__ != name
                ):
                    bound.append(f"{name}.{attr}")
        self.assertEqual(bound, [])
