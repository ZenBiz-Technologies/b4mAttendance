# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class BiometricSyncLog(Document):
	@staticmethod
	def clear_old_logs(days=90):
		"""Used by Log Settings housekeeping."""
		import frappe
		from frappe.query_builder import Interval
		from frappe.query_builder.functions import Now

		table = frappe.qb.DocType("Biometric Sync Log")
		frappe.db.delete(table, filters=(table.creation < (Now() - Interval(days=days))))
