"""Refuse over-long comment HTML before Frappe scans it for data-URI images.

add_comment and update_comment in frappe.desk.form.utils run that scan after
their permission checks and before any document hook; its regex is quadratic in
the content length, so one long comment could hold a worker.
"""

import functools

import frappe
from frappe import _

# Characters (len). The scan's worst case grows with the square of the length:
# about 3 s at this limit on one modern core, 46 s at 256 KiB.
MAX_COMMENT_HTML_LENGTH = 64 * 1024


class CommentTooLongError(frappe.ValidationError):
    """Comment content past MAX_COMMENT_HTML_LENGTH."""


def _bound(extract):
    @functools.wraps(extract)
    def bounded_extract(doc, content, *args, **kwargs):
        # Other content passes through: the scan only runs on a string.
        if isinstance(content, str) and len(content) > MAX_COMMENT_HTML_LENGTH:
            frappe.throw(
                _(
                    "This comment is too long ({0} characters; the limit is {1}). Shorten it or attach the content as a file."
                ).format(f"{len(content):,}", f"{MAX_COMMENT_HTML_LENGTH:,}"),
                CommentTooLongError,
            )
        return extract(doc, content, *args, **kwargs)

    bounded_extract._bounds_comment_html = True
    return bounded_extract


def bound_comment_images():
    """Bound the scan frappe.desk.form.utils imported, once per process.

    Runs as a before_request hook: jobs never dispatch a client's cmd.
    """
    import frappe.desk.form.utils as form_utils

    # Read the name directly, so a Frappe version without it fails loudly.
    if getattr(form_utils.extract_images_from_html, "_bounds_comment_html", False):
        return
    form_utils.extract_images_from_html = _bound(form_utils.extract_images_from_html)
