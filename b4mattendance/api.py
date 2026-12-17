"""Whitelisted endpoints: buttons, the dashboard page, and the inbound webhook."""

import hmac

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_system_timezone, getdate, now_datetime, nowdate

from b4mattendance.biometric import collector, employee_sync, tasks
from b4mattendance.biometric.normalize import (
	ID_DEVICE,
	ID_EMPLOYEE,
	ID_SALARYBOX,
	SOURCE_WEBHOOK,
	generic_punch,
)
from b4mattendance.biometric.processor import ingest, process_pending
from b4mattendance.biometric.providers import ProviderError, get_provider
from b4mattendance.biometric.settings import MANAGER_ROLES, get_settings, provider_config, require_manager
from b4mattendance.biometric.sync_log import SyncRun
from b4mattendance.biometric.zk_device import DeviceUnreachable, device_info, erase_punches, list_users


def has_app_permission():
	"""Show the app tile to the people who run attendance."""
	return bool(set((*MANAGER_ROLES, "HR User")) & set(frappe.get_roles()))


# ---------------------------------------------------------------------------
# collection
# ---------------------------------------------------------------------------
@frappe.whitelist(methods=["POST"])
def sync_now():
	"""Queue a full collection now (every source, ignoring intervals)."""
	require_manager()
	tasks.enqueue_collection(force=True)
	return _("Sync queued. The dashboard refreshes when it finishes.")


@frappe.whitelist(methods=["POST"])
def pull_central_range(from_date, to_date):
	"""Re-read the central application for a date range (back-fill)."""
	require_manager()
	if getdate(from_date) > getdate(to_date):
		frappe.throw(_("From Date must be before To Date."))
	frappe.enqueue(
		"b4mattendance.api._pull_central_range_job",
		from_date=from_date,
		to_date=to_date,
		queue="long",
		timeout=3000,
	)
	return _("Back-fill queued.")


def _pull_central_range_job(from_date, to_date):
	collector.pull_central(from_date=from_date, to_date=to_date)
	with SyncRun("Punch Processing", source="System", swallow=True) as run:
		process_pending(run=run)


@frappe.whitelist(methods=["POST"])
def process_queue():
	"""Process Pending/Unmapped/Failed punches now."""
	require_manager()
	with SyncRun("Punch Processing", source="System", swallow=True) as run:
		tally = process_pending(run=run)
	return tally


@frappe.whitelist(methods=["POST"])
def reprocess_punches(names):
	"""Reset selected punches (list view action) and process them again."""
	require_manager()
	names = frappe.parse_json(names) if isinstance(names, str) else names
	for name in names:
		frappe.db.set_value("Biometric Punch", name, {"status": "Pending", "retry_count": 0, "error": None})
	with SyncRun("Punch Processing", source="System", swallow=True) as run:
		return process_pending(names=names, run=run)


@frappe.whitelist(methods=["POST"])
def reprocess_attendance(from_date, to_date, employee=None):
	"""Mark attendance again from check-ins for a period (optionally one employee)."""
	require_manager()
	if getdate(from_date) > getdate(to_date):
		frappe.throw(_("From Date must be before To Date."))
	frappe.enqueue(
		"b4mattendance.biometric.attendance.run_reprocess",
		queue="long",
		timeout=3000,
		job_id=f"b4m_attendance::{employee or 'all'}::{from_date}::{to_date}",
		deduplicate=True,
		from_date=from_date,
		to_date=to_date,
		employee=employee or None,
	)
	return _("Attendance reprocessing queued. See Sync Logs for the result.")


@frappe.whitelist()
def test_central_connection():
	require_manager()
	try:
		return {"ok": True, "message": get_provider(provider_config()).test_connection()}
	except ProviderError as trouble:
		return {"ok": False, "message": str(trouble)}


# ---------------------------------------------------------------------------
# devices
# ---------------------------------------------------------------------------
def _device(name):
	require_manager()
	return frappe.get_doc("Biometric Device", name)


@frappe.whitelist()
def test_device(device):
	doc = _device(device)
	try:
		info = device_info(doc)
	except DeviceUnreachable as trouble:
		frappe.db.set_value(
			"Biometric Device", doc.name, {"status": "Offline", "last_error": str(trouble)[:500]}
		)
		return {"ok": False, "message": str(trouble)}
	summary = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in info.items())
	frappe.db.set_value(
		"Biometric Device",
		doc.name,
		{
			"status": "Online",
			"last_error": None,
			"device_info": summary[:1000],
			"serial_number": info.get("serial_number"),
			"firmware": info.get("firmware"),
		},
	)
	return {"ok": True, "message": summary, "info": info}


@frappe.whitelist(methods=["POST"])
def pull_device_now(device, full=0):
	doc = _device(device)
	frappe.enqueue(
		"b4mattendance.api._pull_device_job",
		device=doc.name,
		full=cint(full),
		queue="long",
		timeout=1500,
		job_id=f"b4m_pull_device::{doc.name}",
		deduplicate=True,
	)
	return _("Reading {0} in the background.").format(doc.name)


def _pull_device_job(device, full=0):
	collector.pull_device(device, full=bool(full))
	with SyncRun("Punch Processing", source="System", swallow=True) as run:
		process_pending(run=run)


@frappe.whitelist()
def device_users(device):
	doc = _device(device)
	users = list_users(doc)
	mapped = dict(
		frappe.get_all(
			"Employee",
			filters={"attendance_device_id": ["in", [u["user_id"] for u in users] or [""]]},
			fields=["attendance_device_id", "name"],
			as_list=True,
		)
	)
	for user in users:
		user["employee"] = mapped.get(user["user_id"])
	return users


@frappe.whitelist(methods=["POST"])
def push_employees_to_device(device):
	doc = _device(device)
	frappe.enqueue(
		"b4mattendance.biometric.employee_sync.push_all_to_device",
		device_name=doc.name,
		queue="long",
		timeout=1500,
		job_id=f"b4m_push_device::{doc.name}",
		deduplicate=True,
	)
	return _("Pushing employees to {0} in the background.").format(doc.name)


@frappe.whitelist(methods=["POST"])
def clear_device_memory(device, confirm_name):
	"""Irreversible. The form makes the user type the device name back."""
	doc = _device(device)
	if confirm_name != doc.name:
		frappe.throw(_("The name you typed does not match the device."))
	with SyncRun("Device Action", source="Device", device=doc.name, swallow=False) as run:
		# Read first, so nothing on the device is lost before it is staged.
		collector.pull_device(doc.name, full=True)
		erase_punches(doc)
		run.line(
			f"Punches read, then the attendance memory of {doc.name} was erased by {frappe.session.user}"
		)
	return _("Device memory cleared.")


# ---------------------------------------------------------------------------
# employees
# ---------------------------------------------------------------------------
@frappe.whitelist(methods=["POST"])
def push_employee(employee):
	require_manager()
	return employee_sync.sync_employee(employee, phone_changed=False)


@frappe.whitelist(methods=["POST"])
def push_all_employees_to_central():
	require_manager()
	frappe.enqueue(
		"b4mattendance.biometric.employee_sync.push_all_to_central",
		queue="long",
		timeout=3000,
		job_id="b4m_push_all_central",
		deduplicate=True,
	)
	return _("Pushing all active employees to the central application in the background.")


# ---------------------------------------------------------------------------
# inbound webhook (central application pushes punches)
# ---------------------------------------------------------------------------
@frappe.whitelist(allow_guest=True, methods=["POST"])
def receive_punches():
	"""POST /api/method/b4mattendance.api.receive_punches

	Header ``X-Biometric-Token: <Webhook Token>``. Body: one punch object, a
	list, or ``{"punches": [...]}`` in the proposal's format.
	"""
	settings = get_settings()
	token = settings.get_password("webhook_token", raise_exception=False) if settings.webhook_token else None
	given = frappe.get_request_header("X-Biometric-Token") or ""
	if not (settings.enabled and settings.enable_webhook and token and hmac.compare_digest(given, token)):
		frappe.local.response.http_status_code = 401
		return {"ok": False, "message": "unauthorised"}

	body = frappe.request.get_json(silent=True)
	rows = body.get("punches") if isinstance(body, dict) and "punches" in body else body
	rows = rows if isinstance(rows, list) else [rows] if isinstance(rows, dict) else []
	id_type = {"Employee ID": ID_EMPLOYEE, "SalaryBox ID": ID_SALARYBOX}.get(
		settings.webhook_employee_key, ID_DEVICE
	)

	frappe.set_user("Administrator")
	punches, rejected = [], []
	for position, row in enumerate(rows):
		try:
			punches.append(
				generic_punch(
					row, get_system_timezone(), SOURCE_WEBHOOK, id_type, settings.central_timezone or None
				)
			)
		except (ValueError, TypeError) as trouble:
			rejected.append({"index": position, "error": str(trouble)})

	with SyncRun("Webhook", source=SOURCE_WEBHOOK, swallow=True) as run:
		stored = ingest(punches, run)
		run.count(fetched=len(rows), duplicates=stored["duplicates"], failed=len(rejected))
		for item in rejected:
			run.error(f"row {item['index']}: {item['error']}")
		process_pending(run=run)
	return {
		"ok": True,
		"received": len(rows),
		"stored": stored["created"],
		"duplicates": stored["duplicates"],
		"rejected": rejected,
	}


# ---------------------------------------------------------------------------
# dashboard
# ---------------------------------------------------------------------------
@frappe.whitelist()
def dashboard_data(days=14):
	if not has_app_permission():
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	settings = get_settings()
	today = nowdate()
	days = max(1, min(cint(days) or 14, 90))

	def punches(status):
		return frappe.db.count("Biometric Punch", {"status": status})

	checkins_today = frappe.db.count("Employee Checkin", {"time": [">=", today]})
	punched_today = set(
		frappe.db.sql_list(
			"""select distinct c.employee from `tabEmployee Checkin` c
			join `tabEmployee` e on e.name = c.employee
			where c.time >= %s and e.status = 'Active'""",
			today,
		)
	)
	present_today = len(punched_today)
	devices = frappe.get_all(
		"Biometric Device",
		fields=[
			"name",
			"enabled",
			"status",
			"ip_address",
			"port",
			"branch",
			"last_read",
			"last_success",
			"last_punch_time",
			"last_error",
			"sync_employees",
		],
		order_by="name asc",
	)
	active_employees = frappe.db.count("Employee", {"status": "Active"})
	no_device_id = frappe.db.count(
		"Employee", {"status": "Active", "attendance_device_id": ["is", "not set"]}
	)
	no_central_id = frappe.db.count("Employee", {"status": "Active", "b4m_salarybox_id": ["is", "not set"]})
	inactive_employees = frappe.db.count("Employee", {"status": ["!=", "Active"]})
	inactive_punches = frappe.db.count(
		"Biometric Punch", {"status": "Ignored", "error": ["like", "Employee % is %"]}
	)
	employees = frappe.get_all(
		"Employee",
		filters={"status": "Active"},
		fields=[
			"name",
			"employee_name",
			"department",
			"date_of_joining",
			"attendance_device_id",
			"b4m_salarybox_id",
		],
		order_by="name asc",
	)
	id_field = "attendance_device_id" if settings.collection_mode == "Direct Devices" else "b4m_salarybox_id"
	linked = sum(1 for e in employees if e.get(id_field))
	not_punched = [
		{
			"name": e.name,
			"employee_name": e.employee_name,
			"department": e.department,
			"linked": bool(e.get(id_field)),
		}
		for e in employees
		if e.name not in punched_today
	]
	# linked employees first: a missing punch from them is worth a look; unlinked ones cannot punch yet
	not_punched.sort(key=lambda e: (not e["linked"], e["name"]))

	start = add_days(today, -(days - 1))
	daily = frappe.db.sql(
		"""select date(time) as day, count(*) as total, count(distinct employee) as people
		from `tabEmployee Checkin` where time >= %s group by date(time) order by day""",
		start,
		as_dict=True,
	)
	by_day = {str(r.day): r for r in daily}
	labels = [str(add_days(start, i)) for i in range(days)]
	punched_by_day = {
		str(r.day): cint(r.people)
		for r in frappe.db.sql(
			"""select date(c.time) as day, count(distinct c.employee) as people
			from `tabEmployee Checkin` c join `tabEmployee` e on e.name = c.employee
			where c.time >= %s and e.status = 'Active' group by date(c.time)""",
			start,
			as_dict=True,
		)
	}

	def active_on(day):
		day = getdate(day)
		return sum(1 for e in employees if not e.date_of_joining or getdate(e.date_of_joining) <= day)

	by_source = frappe.db.sql(
		"""select source, count(*) as total from `tabBiometric Punch`
		where punch_time >= %s group by source""",
		start,
		as_dict=True,
	)
	recent_logs = frappe.get_all(
		"Biometric Sync Log",
		fields=[
			"name",
			"sync_type",
			"source",
			"device",
			"status",
			"started_on",
			"duration",
			"fetched",
			"created",
			"duplicates",
			"failed",
		],
		order_by="started_on desc",
		limit=12,
	)
	unmapped = frappe.db.sql(
		"""select biometric_user_id, id_type, source, coalesce(device, external_device_id, '') as device,
		count(*) as punches, max(punch_time) as last_seen
		from `tabBiometric Punch` where status = 'Unmapped'
		group by biometric_user_id, id_type, source, coalesce(device, external_device_id, '')
		order by punches desc limit 10""",
		as_dict=True,
	)
	return {
		"settings": {
			"enabled": settings.enabled,
			"mode": settings.collection_mode,
			"provider": settings.central_provider,
			"last_central_sync": settings.last_central_sync,
			"last_central_status": settings.last_central_status,
			"push_central": settings.push_employees_to_central,
			"push_devices": settings.push_employees_to_devices,
			"webhook": settings.enable_webhook,
		},
		"kpi": {
			"checkins_today": checkins_today,
			"present_today": present_today,
			"active_employees": active_employees,
			"pending": punches("Pending"),
			"unmapped": punches("Unmapped"),
			"failed": punches("Failed"),
			"devices_total": len(devices),
			"devices_online": sum(1 for d in devices if d.enabled and d.status == "Online"),
			"devices_offline": sum(1 for d in devices if d.enabled and d.status == "Offline"),
			"no_device_id": no_device_id,
			"no_central_id": no_central_id,
			"linked": linked,
			"not_linked": active_employees - linked,
			"not_punched_today": active_employees - present_today,
			"inactive_employees": inactive_employees,
			"inactive_punches": inactive_punches,
		},
		"chart": {
			"labels": labels,
			"checkins": [cint(by_day[d].total) if d in by_day else 0 for d in labels],
			"people": [cint(by_day[d].people) if d in by_day else 0 for d in labels],
			"punched": [punched_by_day.get(d, 0) for d in labels],
			"not_punched": [max(active_on(d) - punched_by_day.get(d, 0), 0) for d in labels],
		},
		"not_punched": not_punched[:100],
		"by_source": by_source,
		"devices": devices,
		"recent_logs": recent_logs,
		"unmapped": unmapped,
		"running": collector.lock_holder(),
		"can_manage": bool(set(MANAGER_ROLES) & set(frappe.get_roles())),
		"server_time": now_datetime(),
	}
