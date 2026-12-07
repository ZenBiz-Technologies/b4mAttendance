# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt
"""Identifiers seen in punches that match no Employee: fix the mapping, then reprocess."""

import frappe
from frappe import _


def execute(filters=None):
	rows = frappe.db.sql(
		"""
		select biometric_user_id, id_type, source,
			coalesce(device, external_device_id, '') as device,
			count(*) as punches, min(punch_time) as first_seen, max(punch_time) as last_seen
		from `tabBiometric Punch`
		where status = 'Unmapped'
		group by biometric_user_id, id_type, source, coalesce(device, external_device_id, '')
		order by punches desc
		""",
		as_dict=True,
	)
	columns = [
		{"fieldname": "biometric_user_id", "label": _("Identifier"), "fieldtype": "Data", "width": 150},
		{"fieldname": "id_type", "label": _("Matches Employee Field"), "fieldtype": "Data", "width": 180},
		{"fieldname": "source", "label": _("Source"), "fieldtype": "Data", "width": 110},
		{"fieldname": "device", "label": _("Device / Branch"), "fieldtype": "Data", "width": 150},
		{"fieldname": "punches", "label": _("Punches"), "fieldtype": "Int", "width": 90},
		{"fieldname": "first_seen", "label": _("First Seen"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "last_seen", "label": _("Last Seen"), "fieldtype": "Datetime", "width": 160},
	]
	return columns, rows
