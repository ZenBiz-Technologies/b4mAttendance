# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class BiometricPunch(Document):
	"""A raw punch staged before it becomes an Employee Checkin.

	Created only by the integration (source_key is unique, so a punch read
	twice is stored once). See b4mattendance.biometric.processor.
	"""
