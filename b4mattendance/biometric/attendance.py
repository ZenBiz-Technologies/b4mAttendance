"""Mark attendance again from check-ins, for a period.

HRMS marks attendance once per day, from the check-ins it has at that moment,
and a check-in gets its shift only when it is saved. So a day stays wrong when:

- punches arrived late (back-fill, a failed sync fixed later, HR adding a
  missed check-out by hand) after HRMS had already marked the day Absent; HRMS
  then skips those check-ins because the day already has attendance;
- a check-in was saved before the employee had a shift, so it has none.

`reprocess` puts such days right: it cancels the attendance that came from
check-ins (or an Absent on a day that does have check-ins), works out each
check-in's shift again, and lets HRMS mark the days with its own rules.
Attendance from a Leave Application or an Attendance Request is never touched.
"""

from collections import defaultdict

import frappe
from frappe.utils import add_days, get_datetime, getdate

CHECKIN = "Employee Checkin"
ATTENDANCE = "Attendance"
SHIFT_FIELDS = (
	"shift",
	"shift_start",
	"shift_end",
	"shift_actual_start",
	"shift_actual_end",
	"offshift",
	"overtime_type",
)


def reprocess(from_date, to_date, employee=None, run=None) -> dict:
	from_date, to_date = getdate(from_date), getdate(to_date)
	tally = {
		"attendance_cancelled": 0,
		"attendance_kept": 0,
		"checkins": 0,
		"checkins_without_shift": 0,
		"attendance_marked": 0,
		"errors": 0,
	}

	filters = {"time": ["between", [get_datetime(from_date), get_datetime(add_days(to_date, 1))]]}
	if employee:
		filters["employee"] = employee
	checkins = frappe.get_all(CHECKIN, filters=filters, fields=["name", "employee", "time", "attendance"])
	checkins = [c for c in checkins if getdate(c.time) <= to_date]
	if not checkins:
		_line(run, "No check-ins in this period.")
		return tally

	days = {(c.employee, getdate(c.time)) for c in checkins}
	linked = {c.attendance for c in checkins if c.attendance}
	employees = sorted({c.employee for c in checkins})

	# 1. cancel the attendance these check-ins should decide
	started = frappe.utils.now_datetime()
	rows = frappe.get_all(
		ATTENDANCE,
		filters={
			"docstatus": 1,
			"employee": ["in", employees],
			"attendance_date": ["between", [from_date, to_date]],
		},
		fields=["name", "employee", "attendance_date", "status", "leave_application", "attendance_request"],
	)
	for row in rows:
		ours = row.name in linked or (
			row.status == "Absent" and (row.employee, getdate(row.attendance_date)) in days
		)
		if not ours or row.leave_application or row.attendance_request:
			tally["attendance_kept"] += 1
			continue
		try:
			frappe.get_doc(ATTENDANCE, row.name).cancel()
			tally["attendance_cancelled"] += 1
		except Exception as trouble:
			frappe.db.rollback()
			tally["errors"] += 1
			_error(
				run, f"Attendance {row.name} ({row.employee}, {row.attendance_date}) not cancelled: {trouble}"
			)
		frappe.db.commit()

	# 2. give every check-in a fresh chance: shift worked out again, not skipped
	shifts, without_shift = set(), defaultdict(int)
	for row in checkins:
		doc = frappe.get_doc(CHECKIN, row.name)
		if doc.attendance:  # still linked: its attendance was kept on purpose
			continue
		try:
			doc.skip_auto_attendance = 0
			doc.fetch_shift()
		except Exception as trouble:
			tally["errors"] += 1
			_error(run, f"Check-in {doc.name}: {trouble}")
			continue
		values = {f: doc.get(f) for f in SHIFT_FIELDS if doc.meta.has_field(f)}
		values["skip_auto_attendance"] = 0
		frappe.db.set_value(CHECKIN, doc.name, values, update_modified=False)
		tally["checkins"] += 1
		if doc.shift:
			shifts.add(doc.shift)
		else:
			tally["checkins_without_shift"] += 1
			without_shift[doc.employee] += 1
	frappe.db.commit()
	for name, count in sorted(without_shift.items()):
		_line(run, f"{name}: {count} check-ins have no shift (set a Default Shift or a Shift Assignment)")

	# 3. let HRMS mark the days, shift by shift
	for name in sorted(shifts):
		shift = frappe.get_doc("Shift Type", name)
		if not shift.enable_auto_attendance:
			_line(run, f"Shift Type {name}: Enable Auto Attendance is off, attendance not marked")
			continue
		if not shift.last_sync_of_checkin or not shift.process_attendance_after:
			_line(run, f"Shift Type {name}: set Process Attendance After and Last Sync of Checkin")
			continue
		if getdate(shift.process_attendance_after) > from_date:
			_line(run, f"Shift Type {name}: days before {shift.process_attendance_after} are not marked")
		try:
			shift.process_auto_attendance()
			frappe.db.commit()
		except Exception as trouble:
			frappe.db.rollback()
			tally["errors"] += 1
			_error(run, f"Shift Type {name}: {trouble}")

	tally["attendance_marked"] = frappe.db.count(
		ATTENDANCE,
		{
			"docstatus": 1,
			"employee": ["in", employees],
			"attendance_date": ["between", [from_date, to_date]],
			"creation": [">=", started],
		},
	)
	_line(
		run,
		"Attendance: {attendance_cancelled} cancelled and marked again, {attendance_kept} kept, "
		"{attendance_marked} marked; {checkins} check-ins re-read, "
		"{checkins_without_shift} without a shift".format(**tally),
	)
	return tally


def reprocess_absent_days(days) -> None:
	"""After new check-ins: redo the days HRMS had already marked Absent.

	``days`` is an iterable of (employee, date). Each employee's span is queued
	as one job, so punches arriving late still end up as attendance.
	"""
	days = set(days)
	if not days:
		return
	absent = frappe.get_all(
		ATTENDANCE,
		filters={
			"docstatus": 1,
			"status": "Absent",
			"employee": ["in", sorted({e for e, _ in days})],
			"attendance_date": ["between", [min(d for _, d in days), max(d for _, d in days)]],
			"leave_application": ["is", "not set"],
			"attendance_request": ["is", "not set"],
		},
		fields=["employee", "attendance_date"],
	)
	spans = defaultdict(list)
	for row in absent:
		if (row.employee, getdate(row.attendance_date)) in days:
			spans[row.employee].append(getdate(row.attendance_date))
	for employee, dates in spans.items():
		frappe.enqueue(
			"b4mattendance.biometric.attendance.run_reprocess",
			queue="long",
			timeout=3000,
			job_id=f"b4m_attendance::{employee}::{min(dates)}::{max(dates)}",
			deduplicate=True,
			enqueue_after_commit=True,
			from_date=min(dates),
			to_date=max(dates),
			employee=employee,
		)


def run_reprocess(from_date, to_date, employee=None):
	from .sync_log import SyncRun

	who = f" for {employee}" if employee else ""
	with SyncRun("Attendance Reprocess", source="System", swallow=True) as run:
		run.line(f"Reprocess attendance {from_date} to {to_date}{who}")
		tally = reprocess(from_date, to_date, employee, run)
		run.count(created=tally["attendance_marked"], failed=tally["errors"])
	return tally


def _line(run, text):
	if run:
		run.line(text)


def _error(run, text):
	if run:
		run.error(text)
	else:
		frappe.log_error(title="Biometric attendance reprocess", message=text)
