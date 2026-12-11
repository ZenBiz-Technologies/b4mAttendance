import frappe


def execute():
	"""Give failed punches a fresh set of retries after a processing fix."""
	frappe.db.set_value(
		"Biometric Punch",
		{"status": "Failed"},
		{"status": "Pending", "retry_count": 0, "error": None},
		update_modified=False,
	)
