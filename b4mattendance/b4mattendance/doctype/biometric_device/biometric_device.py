# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe
from frappe import _
from frappe.model.document import Document


class BiometricDevice(Document):
	def validate(self):
		self.ip_address = (self.ip_address or "").strip()
		if self.port and not 0 < int(self.port) < 65536:
			frappe.throw(_("Port must be between 1 and 65535."))
		if self.timezone:
			try:
				ZoneInfo(self.timezone.strip())
			except ZoneInfoNotFoundError, ValueError:
				frappe.throw(_("{0} is not a valid time zone (e.g. Asia/Kolkata).").format(self.timezone))
		clash = frappe.db.get_value(
			"Biometric Device",
			{"ip_address": self.ip_address, "port": self.port or 4370, "name": ["!=", self.name]},
		)
		if clash:
			frappe.throw(_("{0} already uses {1}:{2}.").format(clash, self.ip_address, self.port or 4370))
