"""ERPNext is the employee master: push changes to the central app and devices."""

import frappe
from frappe.utils import cint, now_datetime

from .normalize import clean_person_name, clean_phone, salarybox_gender
from .providers import ProviderError, get_provider
from .settings import get_settings, provider_config
from .sync_log import SyncRun
from .zk_device import DeviceUnreachable, sync_users

DEVICE = "Biometric Device"
WATCHED_FIELDS = (
	"employee_name",
	"first_name",
	"last_name",
	"status",
	"attendance_device_id",
	"cell_number",
	"branch",
	"department",
	"designation",
	"company_email",
	"personal_email",
	"gender",
	"date_of_joining",
	"date_of_birth",
	"company",
	"b4m_sync_to_devices",
)


# ---------------------------------------------------------------------------
# doc_events
# ---------------------------------------------------------------------------
def on_employee_update(doc, method=None):
	"""Queue a push when a field the attendance side cares about changed."""
	if doc.flags.from_biometric_sync or frappe.flags.in_import or frappe.flags.in_install:
		return
	settings = get_settings()
	if not settings.enabled or not (settings.push_employees_to_central or settings.push_employees_to_devices):
		return

	before = doc.get_doc_before_save()
	if before and not any(before.get(f) != doc.get(f) for f in WATCHED_FIELDS):
		return
	old_device_id = before.attendance_device_id if before else None
	phone_changed = bool(before) and before.get("cell_number") != doc.get("cell_number")

	frappe.enqueue(
		"b4mattendance.biometric.employee_sync.sync_employee",
		employee=doc.name,
		old_device_id=old_device_id if old_device_id != doc.attendance_device_id else None,
		phone_changed=phone_changed,
		queue="short",
		job_id=f"b4m_employee_sync::{doc.name}",
		deduplicate=True,
		enqueue_after_commit=True,
	)


# ---------------------------------------------------------------------------
# one employee, every target
# ---------------------------------------------------------------------------
def sync_employee(employee, old_device_id=None, phone_changed=False, targets=("central", "devices")):
	settings = get_settings()
	emp = frappe.get_doc("Employee", employee)
	outcome = []
	if "central" in targets and settings.push_employees_to_central:
		outcome.append(push_to_central(emp, settings, phone_changed=phone_changed))
	if "devices" in targets and settings.push_employees_to_devices:
		outcome.append(push_to_devices([emp], removed_ids=[old_device_id] if old_device_id else []))
	return outcome


def staff_payload(emp, settings) -> dict:
	dial_code = (settings.default_dial_code or "91").strip().lstrip("+")
	payload = {
		"name": clean_person_name(emp.employee_name),
		"phone_number": clean_phone(emp.cell_number, dial_code),
		"dial_code": dial_code,
		"employee_id": None if settings.salarybox_auto_employee_id else emp.name,
		"job_title": emp.designation,
		"joining_date": str(emp.date_of_joining) if emp.date_of_joining else None,
		"date_of_birth": str(emp.date_of_birth) if emp.date_of_birth else None,
		"email": emp.company_email,
		"personal_email": emp.personal_email,
		"gender": salarybox_gender(emp.gender),
		"attendance_device_id": emp.attendance_device_id,
		"company": emp.company,
	}
	if settings.sync_branch and emp.branch:
		payload["branch_names"] = [emp.branch]
	if settings.sync_department and emp.department:
		payload["department_names"] = [
			frappe.db.get_value("Department", emp.department, "department_name") or emp.department
		]
	return payload


def push_to_central(emp, settings=None, phone_changed=False):
	settings = settings or get_settings()
	with SyncRun(
		"Employee Push",
		source="Central API",
		reference_doctype="Employee",
		reference_name=emp.name,
		swallow=True,
	) as run:
		provider = get_provider(provider_config(settings))
		payload = staff_payload(emp, settings)
		payload["phone_changed"] = phone_changed
		external_id = emp.get("b4m_salarybox_id") or None
		result = provider.push_staff(payload, external_id, active=emp.status == "Active")
		run.line(f"{emp.name}: {result.action} - {result.message}")
		if result.action == "skipped":
			run.status = "Skipped"
			run.count(skipped=1)
		else:
			run.count(created=1)
		values = {
			"b4m_central_sync_status": f"{result.action.title()}: {result.message}"[:140],
			"b4m_last_biometric_sync": now_datetime(),
		}
		if result.external_id and result.external_id != external_id:
			values["b4m_salarybox_id"] = result.external_id
		frappe.db.set_value("Employee", emp.name, values, update_modified=False)
	if run.status == "Failed":
		frappe.db.set_value(
			"Employee",
			emp.name,
			{"b4m_central_sync_status": f"Failed: {(run.errors or ['?'])[-1]}"[:140]},
			update_modified=False,
		)
	frappe.db.commit()
	return run.status


def push_to_devices(employees, removed_ids=None, devices=None):
	"""Upsert active employees and remove inactive ones on every eligible device."""
	devices = devices or frappe.get_all(
		DEVICE, filters={"enabled": 1, "sync_employees": 1}, fields=["name", "company", "branch"]
	)
	statuses = []
	for dev in devices:
		upserts, removals = [], list(removed_ids or [])
		for emp in employees:
			if not emp.attendance_device_id:
				continue
			if dev.company and emp.company != dev.company:
				continue
			if dev.branch and emp.branch != dev.branch:
				continue
			if emp.status == "Active" and cint(emp.get("b4m_sync_to_devices", 1)):
				upserts.append({"user_id": emp.attendance_device_id, "name": emp.employee_name})
			else:
				removals.append(emp.attendance_device_id)
		if not upserts and not removals:
			continue

		reference = employees[0].name if len(employees) == 1 else None
		with SyncRun(
			"Employee Push",
			source="Device",
			device=dev.name,
			reference_doctype="Employee" if reference else None,
			reference_name=reference,
			swallow=True,
		) as run:
			device = frappe.get_doc(DEVICE, dev.name)
			result = sync_users(device, upserts, removals)
			run.count(
				fetched=len(upserts) + len(removals),
				created=result["created"] + result["updated"],
				skipped=0,
				failed=len(result["failed"]),
			)
			run.line(
				f"{dev.name}: {result['created']} users created, {result['updated']} updated, "
				f"{result['removed']} removed"
			)
			for failure in result["failed"]:
				run.error(failure)
		statuses.append(run.status)
	return statuses


def push_all_to_central():
	settings = get_settings()
	names = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name")
	counts = {}
	for name in names:
		status = push_to_central(frappe.get_doc("Employee", name), settings)
		counts[status] = counts.get(status, 0) + 1
	return counts


def push_all_to_device(device_name):
	employees = [
		frappe.get_doc("Employee", n)
		for n in frappe.get_all("Employee", filters={"attendance_device_id": ["is", "set"]}, pluck="name")
	]
	dev = frappe.db.get_value(DEVICE, device_name, ["name", "company", "branch"], as_dict=True)
	return push_to_devices(employees, devices=[dev])
