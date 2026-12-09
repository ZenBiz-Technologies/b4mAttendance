import frappe


def execute():
	"""The home workspace was renamed from Biometric Hub to Biometric Attendance."""
	if frappe.db.exists("Workspace", "Biometric Hub"):
		frappe.delete_doc("Workspace", "Biometric Hub", ignore_missing=True, force=True)
