# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe
from frappe import _
from frappe.model.document import Document

from b4mattendance.biometric.normalize import salarybox_base_url


class BiometricIntegrationSettings(Document):
	def validate(self):
		if self.central_provider == "SalaryBox" and self.api_base_url:
			root = salarybox_base_url(self.api_base_url)
			if root != self.api_base_url:
				self.api_base_url = root
				frappe.msgprint(
					_("API Base URL set to {0}. The app adds the endpoint path itself.").format(root),
					alert=True,
				)
		if self.central_timezone:
			try:
				ZoneInfo(self.central_timezone.strip())
			except ZoneInfoNotFoundError, ValueError:
				frappe.throw(
					_("{0} is not a valid time zone (e.g. Asia/Kolkata).").format(self.central_timezone)
				)
		if self.enabled and self.collection_mode in ("Central API", "Both"):
			if self.central_provider == "Generic REST" and not self.api_base_url:
				frappe.throw(_("Set the API Base URL for the Generic REST provider."))
			if not self.api_key:
				frappe.throw(_("Set the API Key / Token for the central attendance application."))
		if self.enable_webhook and not self.webhook_token:
			self.webhook_token = frappe.generate_hash(length=32)
			frappe.msgprint(
				_("A webhook token was generated. Copy it from this form after saving."), alert=True
			)
		seen = set()
		for row in self.shift_mappings:
			key = (row.shift_type, row.source, row.device if row.source == "Device" else None)
			if key in seen:
				frappe.throw(_("Row {0}: duplicate shift source.").format(row.idx))
			seen.add(key)


@frappe.whitelist()
def reveal_webhook_token():
	frappe.only_for(("System Manager", "HR Manager"))
	settings = frappe.get_single("Biometric Integration Settings")
	return settings.get_password("webhook_token", raise_exception=False)
