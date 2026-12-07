"""Install/migrate: custom fields on Employee and Employee Checkin, default settings."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

CUSTOM_FIELDS = {
	"Employee": [
		{
			"fieldname": "b4m_salarybox_id",
			"label": "SalaryBox ID",
			"fieldtype": "Data",
			"insert_after": "attendance_device_id",
			"search_index": 1,
			"no_copy": 1,
			"description": "Staff ID in the central attendance application (filled automatically on push).",
		},
		{
			"fieldname": "b4m_sync_to_devices",
			"label": "Sync to Biometric Devices",
			"fieldtype": "Check",
			"default": "1",
			"insert_after": "b4m_salarybox_id",
		},
		{
			"fieldname": "b4m_central_sync_status",
			"label": "Biometric Sync Status",
			"fieldtype": "Data",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "b4m_sync_to_devices",
		},
		{
			"fieldname": "b4m_last_biometric_sync",
			"label": "Last Biometric Sync",
			"fieldtype": "Datetime",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "b4m_central_sync_status",
		},
	],
	"Employee Checkin": [
		{
			"fieldname": "b4m_source",
			"label": "Biometric Source",
			"fieldtype": "Select",
			"options": "\nDevice\nCentral API\nWebhook",
			"read_only": 1,
			"insert_after": "device_id",
			"in_standard_filter": 1,
		},
		{
			"fieldname": "b4m_biometric_punch",
			"label": "Biometric Punch",
			"fieldtype": "Link",
			"options": "Biometric Punch",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "b4m_source",
		},
	],
}


def after_install():
	make_custom_fields()
	settings = frappe.get_single("Biometric Integration Settings")
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)
	print(
		"\nB4M Attendance is installed. Next:\n"
		"  1. Biometric Integration Settings: pick the collection mode, add the central API key and/or\n"
		"     Biometric Devices, then tick Enable.\n"
		"  2. Employees: fill Attendance Device ID (device user ID) and/or SalaryBox ID.\n"
		"  3. Open the B4M Attendance tile on /desk and press Sync Now.\n"
	)


def after_migrate():
	make_custom_fields()


def make_custom_fields():
	create_custom_fields(CUSTOM_FIELDS, ignore_validate=True, update=True)


def before_uninstall():
	from frappe.custom.doctype.custom_field.custom_field import delete_custom_fields

	delete_custom_fields({dt: [f["fieldname"] for f in fields] for dt, fields in CUSTOM_FIELDS.items()})
