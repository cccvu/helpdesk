import frappe
from frappe import _
from frappe.utils import escape_html, get_datetime, get_url, now_datetime

from helpdesk.data_template import render_data_template, template_error

# A broken custom banner would otherwise log an error on every customer view.
BANNER_ERROR_LOG_INTERVAL = 60 * 60


def is_email_content_empty(content: str | None) -> bool:
    return content is None or content.strip() == ""


def get_default_email_content(type: str) -> str:
    if type == "share_feedback":
        return """\
<p>Hello,</p>
<p>Thanks for reaching out to us. We’d love your feedback on your recent support experience with ticket #{{ doc.name }}.</p>
<a href="{{ url }}" class="btn btn-primary">Share Feedback</a>

<p>Thank you!<br>Support Team</p>"""

    if type == "acknowledgement":
        return """\
<p>Hi,</p>
<br />
<p>Thank you for reaching out to us. We've received your request and created a support ticket.</p>
<p>
    <strong>Ticket ID:</strong> {{ doc.name }}<br />
    <strong>Subject:</strong> {{ doc.subject }}<br />
</p>
<p>Our team is reviewing it and will get back to you shortly.</p>
<br />
<p>Best,<br />Support Team</p>
"""

    if type == "reply_to_agents":
        return """\
<div>
  <p>Hello,</p>
  <p>You have a new reply on the ticket <strong>#{{ doc.name }}</strong>.</p>
  <p><strong>Subject:</strong> {{ doc.subject }}</p>
  <p><strong>Raised By:</strong> {{ doc.raised_by }}</p>
  <p><strong>Priority:</strong> {{ doc.priority }}</p>
   <div style="margin-bottom: 10px">
    <p style="margin-bottom: 20px">Message</p>
    <div
      style="
        background: #f3f5f8;
        padding: 10px;
        border-radius: 4px;
        border: 1px solid #e5e9ee;
      "
    >
      {{ message }}
    </div>
  </div>
  <br />
  <p>
    You can view and respond to this ticket by
    <a href="{{ ticket_url }}">clicking here</a>.
  </p>
  <p>Regards,<br />Support Team</p>
</div>
"""

    if type == "reply_via_agent":
        return """\
<div>
  <h2><strong>Ticket #{{ doc.name }}</strong></h2>
  <h3>You have a new reply on this ticket</h3>
  <br />
  <div style="margin-bottom: 10px">
    <h3 style="margin-bottom: 20px">Message</h3>
    <div
      style="
        background: #f3f5f8;
        padding: 10px;
        border-radius: 4px;
        border: 1px solid #e5e9ee;
      "
    >
      {{ message }}
    </div>
  </div>
  <p>Please visit the customer portal to reply to this message</p>
  <a
    class="btn btn-primary"
    href="{{ ticket_url }}"
    rel="noopener noreferrer"
    target="_blank"
  >View in Portal</a>
  <br />
</div>
"""


default_banner_msg = """Thanks for reaching out 👋. This ticket was created outside our working hours. You can expect the next response by {{ next_working_day }}."""


@frappe.whitelist()
def get_banner_msg():
    """Get current and default banner message for settings UI"""

    current_msg = frappe.db.get_single_value(
        "HD Settings", "outside_working_hours_message"
    )
    enabled = frappe.db.get_single_value("HD Settings", "enable_outside_hours_banner")

    return {
        "default": default_banner_msg,
        "current": current_msg or None,
        "enabled": bool(enabled),
    }


def get_rendered_banner_msg(ticket_id):
    """The outside-hours banner for a ticket, rendered with data only (see
    helpdesk.data_template). A custom message that fails to render is logged
    against the ticket (once an hour) and the default message is shown instead."""
    banner_msg = frappe.db.get_single_value(
        "HD Settings", "outside_working_hours_message"
    )
    ticket = frappe.get_doc("HD Ticket", ticket_id).as_dict()

    response_by = ticket.get("response_by")
    context = get_banner_context(ticket, response_by and get_datetime(response_by))
    rendered = render_data_template(
        banner_msg or default_banner_msg,
        context,
        default=default_banner_msg,
        title=_("Outside working hours banner could not be rendered"),
        reference_doctype="HD Ticket",
        reference_name=ticket.name,
        log_interval=BANNER_ERROR_LOG_INTERVAL,
    )

    return {
        "banner_msg": rendered,
    }


def get_banner_context(ticket: dict, next_working_day_dt) -> dict:
    return {
        "ticket": ticket,
        "next_working_daytime": next_working_day_dt,
        "next_working_day": next_working_day_dt
        and next_working_day_dt.strftime("%A, %d %b"),
        "next_working_date": next_working_day_dt
        and next_working_day_dt.strftime("%d %b"),
        "expected_response": next_working_day_dt
        and next_working_day_dt.strftime("%H:%M, %A, %d %b"),
    }


def get_sample_ticket() -> frappe._dict:
    """A synthetic ticket to trial-render templates with. Never a real ticket:
    a refusal quotes the error, and a template can put field values into one.
    Its subject, sender and description get placeholders, so `|truncate` and
    the like don't fail on them; other fields keep a new ticket's defaults."""
    ticket = frappe.new_doc("HD Ticket").as_dict()
    now = now_datetime()
    ticket.update(
        name="1",
        creation=now,
        modified=now,
        opening_date=now.date(),
        key="sample",
        subject="Sample subject",
        raised_by="sample@example.com",
        description="<p>Sample description</p>",
    )
    return frappe._dict(ticket)


# The context each settings template is rendered with, as its sender builds it.
TEMPLATE_CONTEXTS = {
    "feedback_email_content": lambda doc: {
        "doc": doc,
        "url": f"{get_url()}/ticket-feedback/new?key={doc.key}",
    },
    "acknowledgement_email_content": lambda doc: {"doc": doc},
    "reply_email_to_agent_content": lambda doc: {
        "doc": doc,
        "message": "<p>Message</p>",
        "ticket_url": get_url(f"/helpdesk/tickets/{doc.name}"),
    },
    "reply_via_agent_email_content": lambda doc: {
        "doc": doc,
        "message": "<p>Message</p>",
        "ticket_url": get_url(f"/helpdesk/my-tickets/{doc.name}"),
    },
    "reply_to_template": lambda doc: {"doc": doc},
    "outside_working_hours_message": lambda doc: get_banner_context(
        doc, now_datetime()
    ),
}


def validate_settings_template(
    fieldname: str, template: str | None, sample: dict | None = None
):
    """Refuse a template in HD Settings' `fieldname` that would not render with
    `sample` (get_sample_ticket's by default), and so would be replaced by its
    default when used."""
    if is_email_content_empty(template):
        return
    context = TEMPLATE_CONTEXTS[fieldname](sample or get_sample_ticket())
    error = template_error(template, context)
    if error:
        frappe.throw(
            _("{0} could not be rendered, so it would not be used: {1}").format(
                _(frappe.get_meta("HD Settings").get_label(fieldname)),
                escape_html(error),
            ),
            title=_("Invalid template"),
        )
