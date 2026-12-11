import frappe

from b4mattendance.biometric.processor import CHECKIN, SITE_TIME_FIELDS


def execute():
	"""Fill a site's own check-in time fields, then give failed punches a fresh start.

	On sites whose own app adds custom_in_time / custom_out_time to Employee Checkin
	and reads them when an OUT is saved, OUT punches failed because the check-ins
	made by this app left them empty.
	"""
	meta = frappe.get_meta(CHECKIN)
	for log_type, field in SITE_TIME_FIELDS.items():
		if not meta.has_field(field):
			continue
		rows = frappe.get_all(
			CHECKIN,
			filters={"b4m_source": ["is", "set"], "log_type": log_type, field: ["is", "not set"]},
			fields=["name", "time"],
		)
		for row in rows:
			frappe.db.set_value(
				CHECKIN, row.name, field, row.time.strftime("%H:%M:%S"), update_modified=False
			)

	frappe.db.set_value(
		"Biometric Punch",
		{"status": "Failed"},
		{"status": "Pending", "retry_count": 0, "error": None},
		update_modified=False,
	)
