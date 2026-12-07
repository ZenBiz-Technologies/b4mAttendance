# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt
"""First IN, last OUT and hours per employee per day, from Employee Checkin."""

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, nowdate


def execute(filters=None):
	filters = frappe._dict(filters or {})
	from_date = getdate(filters.from_date or add_days(nowdate(), -6))
	to_date = getdate(filters.to_date or nowdate())

	conditions = ["ec.time >= %(from)s", "ec.time < %(to)s"]
	values = {"from": from_date, "to": add_days(to_date, 1)}
	for key, column in (
		("employee", "ec.employee"),
		("company", "e.company"),
		("branch", "e.branch"),
		("department", "e.department"),
	):
		if filters.get(key):
			conditions.append(f"{column} = %({key})s")
			values[key] = filters[key]
	if filters.get("source"):
		conditions.append("ec.b4m_source = %(source)s")
		values["source"] = filters.source

	rows = frappe.db.sql(
		f"""
		select date(ec.time) as day, ec.employee, e.employee_name, e.branch, e.department,
			min(ec.time) as first_punch, max(ec.time) as last_punch,
			min(case when ec.log_type = 'IN' then ec.time end) as first_in,
			max(case when ec.log_type = 'OUT' then ec.time end) as last_out,
			count(*) as punches,
			group_concat(distinct coalesce(ec.device_id, '') separator ', ') as devices
		from `tabEmployee Checkin` ec
		join `tabEmployee` e on e.name = ec.employee
		where {" and ".join(conditions)}
		group by date(ec.time), ec.employee
		order by day desc, ec.employee
		""",
		values,
		as_dict=True,
	)
	for row in rows:
		start = row.first_in or row.first_punch
		end = row.last_out or row.last_punch
		row.hours = flt((end - start).total_seconds() / 3600, 2) if end and start and end > start else 0
		row.flag = "" if row.punches % 2 == 0 else _("Odd punches")

	columns = [
		{"fieldname": "day", "label": _("Date"), "fieldtype": "Date", "width": 100},
		{
			"fieldname": "employee",
			"label": _("Employee"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 130,
		},
		{"fieldname": "employee_name", "label": _("Name"), "fieldtype": "Data", "width": 170},
		{"fieldname": "branch", "label": _("Branch"), "fieldtype": "Link", "options": "Branch", "width": 110},
		{"fieldname": "first_in", "label": _("First IN"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "last_out", "label": _("Last OUT"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "hours", "label": _("Hours"), "fieldtype": "Float", "precision": 2, "width": 80},
		{"fieldname": "punches", "label": _("Punches"), "fieldtype": "Int", "width": 80},
		{"fieldname": "flag", "label": _("Check"), "fieldtype": "Data", "width": 110},
		{"fieldname": "devices", "label": _("Devices"), "fieldtype": "Data", "width": 180},
	]
	return columns, rows
