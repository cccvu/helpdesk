"""Keep an update from changing which record a stored document is.

On a loaded document, Document.update refuses __islocal, another name and
another doctype, so the save that follows writes that same record or nothing.
"""

from collections.abc import Mapping

import frappe
from frappe import _
from frappe.model.document import Document


def _guard(update):
    def guarded_update(self, d):
        if (
            isinstance(d, Mapping)
            and getattr(self, "name", None)
            # set by the record's own load, so loading and new documents pass
            and "creation" in self.__dict__
            and not self.__dict__.get("__islocal")
            and (
                "__islocal" in d
                or ("name" in d and not _same_name(d["name"], self.name))
                or ("doctype" in d and d["doctype"] != self.doctype)
            )
        ):
            frappe.throw(
                _(
                    "An update can't save a record as new or change its name or doctype."
                ),
                frappe.PermissionError,
            )
        return update(self, d)

    guarded_update._refuses_identity_changes = True
    return guarded_update


def _same_name(value, name) -> bool:
    # Names compare case-insensitively in the database.
    return value is not None and str(value).lower() == str(name).lower()


def refuse_identity_changes():
    """Install the guard on Document.update, once per process.

    Runs as a before_request and before_job hook, before any handler or job.
    """
    if getattr(Document.update, "_refuses_identity_changes", False):
        return
    Document.update = _guard(Document.update)
