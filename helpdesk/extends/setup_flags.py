import frappe


def setting_up(importing: bool = False) -> bool:
    """Whether Frappe is installing, uninstalling, migrating, running patches or
    syncing fixtures, when the desk guards let standard records through. With
    importing, a data import (frappe.flags.in_import) counts too."""
    flags = frappe.flags
    return bool(
        flags.in_install
        or flags.in_uninstall
        or flags.in_migrate
        or flags.in_patch
        or flags.in_fixtures
        or (importing and flags.in_import)
    )
