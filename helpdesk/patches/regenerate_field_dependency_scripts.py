import frappe

from helpdesk.api.settings.field_dependency import rebuild_field_dependency_script


def execute():
    """Rewrite each field-dependency form script with the current generator,
    from the mapping and criteria kept in its trailer lines, so values are
    written as JSON strings. A rewrite touches neither the form customization
    nor the modified time, and a second run changes nothing.

    A script that can't be rebuilt (see rebuild_field_dependency_script) is
    turned off the way the settings page does it, so the child field's
    display and mandatory rules go with it, and an Error Log names it. Its
    script is left as it is, and turning it back on is refused until it is
    saved again with valid fields and mapping.
    """
    scripts = frappe.get_all(
        "HD Form Script",
        filters={"name": ["like", "Field Dependency-%"], "is_standard": 1},
        fields=["name", "script", "enabled"],
    )
    for row in scripts:
        script = rebuild_field_dependency_script(row.name, row.script)
        if script is None:
            if row.enabled:
                disable(row.name)
        elif script != row.script:
            frappe.db.set_value(
                "HD Form Script", row.name, "script", script, update_modified=False
            )


def disable(name):
    doc = frappe.get_doc("HD Form Script", name)
    doc.enabled = 0
    doc.save(ignore_permissions=True)
    message = f"Disabled HD Form Script {name}: it can't be regenerated"
    print(message)
    frappe.log_error(
        title="Field dependency disabled",
        message=message,
        reference_doctype="HD Form Script",
        reference_name=name,
    )
