"""From raw punches to Employee Checkin.

Two steps, kept apart on purpose:

1. ``ingest`` stores every new punch as a Biometric Punch (status Pending).
   Its ``source_key`` is unique, so reading the same punch again - the same
   device twice, a webhook and a later API pull - never makes a second row.
2. ``process_pending`` turns Pending/Unmapped/Failed punches into Employee
   Checkin, oldest first across every source, so a person who enters by one
   door and leaves by another reads as one day.
"""

import frappe
from frappe.utils import cint, getdate, now_datetime

from .normalize import ID_DEVICE, ID_EMPLOYEE, ID_SALARYBOX, NormalizedPunch
from .punch_rules import BREAK_TYPES, REPEAT, DirectionRule, Reading, break_to_log_type
from .settings import get_settings, rule_settings

PUNCH = "Biometric Punch"
CHECKIN = "Employee Checkin"
EMPLOYEE_FIELD = {
	ID_DEVICE: "attendance_device_id",
	ID_SALARYBOX: "b4m_salarybox_id",
	ID_EMPLOYEE: "name",
}
BATCH = 500
REALTIME_EVENT = "b4m_biometric_update"


# ---------------------------------------------------------------------------
# 1. ingest
# ---------------------------------------------------------------------------
def ingest(punches: list[NormalizedPunch], run=None) -> dict:
	"""Store punches not seen before. Returns {"fetched", "created", "duplicates", "requeued"}.

	A punch read again that is already stored but never became a check-in (it
	Failed, or its Employee Checkin was deleted since) is put back in the queue,
	so a back-dated re-sync fills in exactly what is missing.
	"""
	result = {"fetched": len(punches), "created": 0, "duplicates": 0, "requeued": 0}
	by_key = {}
	for punch in punches:
		by_key.setdefault(punch.source_key, punch)
	result["duplicates"] += len(punches) - len(by_key)

	keys = list(by_key)
	for start in range(0, len(keys), BATCH):
		chunk = keys[start : start + BATCH]
		stored = frappe.get_all(
			PUNCH,
			filters={"source_key": ["in", chunk]},
			fields=["name", "source_key", "status", "employee_checkin"],
		)
		known = {row.source_key for row in stored}
		result["requeued"] += requeue_missing(stored)
		for key in chunk:
			if key in known:
				result["duplicates"] += 1
				continue
			punch = by_key[key]
			try:
				doc = frappe.get_doc(
					{
						"doctype": PUNCH,
						"source_key": key,
						"source": punch.source,
						"device": punch.device,
						"external_device_id": punch.external_device_id,
						"biometric_user_id": punch.identifier,
						"id_type": punch.id_type,
						"punch_time": punch.punch_time,
						"punch_type": punch.punch_type,
						"status": "Pending",
						"latitude": punch.latitude,
						"longitude": punch.longitude,
						"sync_log": run.name if run else None,
						"raw_data": frappe.as_json(punch.raw, indent=None) if punch.raw else None,
					}
				)
				doc.flags.ignore_links = True  # the employee is resolved later, the device may be gone
				doc.insert(ignore_permissions=True)
				result["created"] += 1
			except frappe.DuplicateEntryError, frappe.UniqueValidationError:
				result["duplicates"] += 1  # another run stored it a moment ago
		frappe.db.commit()
	return result


def requeue_missing(stored) -> int:
	"""Put stored punches that have no Employee Checkin back to Pending.

	Failed punches get a fresh set of retries; Processed punches whose check-in
	was deleted are made again. Duplicate, Ignored, Unmapped and Pending ones are
	left alone (Unmapped are retried hourly anyway).
	"""
	gone = set()
	linked = [row.employee_checkin for row in stored if row.status == "Processed" and row.employee_checkin]
	if linked:
		gone = set(linked) - set(frappe.get_all(CHECKIN, filters={"name": ["in", linked]}, pluck="name"))
	names = [
		row.name
		for row in stored
		if row.status == "Failed"
		or (row.status == "Processed" and (not row.employee_checkin or row.employee_checkin in gone))
	]
	for name in names:
		frappe.db.set_value(
			PUNCH,
			name,
			{"status": "Pending", "retry_count": 0, "error": None, "employee_checkin": None},
			update_modified=False,
		)
	return len(names)


# ---------------------------------------------------------------------------
# 2. process
# ---------------------------------------------------------------------------
class Processor:
	def __init__(self, settings=None):
		self.settings = settings or get_settings()
		rules = rule_settings(self.settings)
		self.repeat_window = rules["repeat_window_minutes"]
		self.open_shift_limit = rules["open_shift_limit_hours"]
		self.max_retries = cint(self.settings.max_retries) or 5
		self.record_breaks = self.settings.break_punch_handling == "Record as OUT/IN"
		self._employees = {}
		self._device_modes = {}
		self._device_coords = {}
		self.latest = {}  # employee -> Reading, the newest check-in this run knows of
		self.days = set()  # (employee, date) of the check-ins this run made
		self.tally = {"processed": 0, "duplicates": 0, "unmapped": 0, "ignored": 0, "failed": 0}

	# -- lookups --------------------------------------------------------------
	def employee_for(self, id_type, identifier):
		cache_key = (id_type, identifier)
		if cache_key not in self._employees:
			field = EMPLOYEE_FIELD.get(id_type, "attendance_device_id")
			row = frappe.db.get_value(
				"Employee", {field: identifier}, ["name", "status", "employee_name"], as_dict=True
			)
			self._employees[cache_key] = row
		return self._employees[cache_key]

	def device_mode(self, device):
		if not device:
			return "AUTO"
		if device not in self._device_modes:
			row = (
				frappe.db.get_value(
					"Biometric Device", device, ["punch_direction", "latitude", "longitude"], as_dict=True
				)
				or {}
			)
			self._device_modes[device] = row.get("punch_direction") or "AUTO"
			self._device_coords[device] = (row.get("latitude"), row.get("longitude"))
		return self._device_modes[device]

	def previous_checkin(self, employee, moment):
		row = frappe.db.get_value(
			CHECKIN,
			{"employee": employee, "time": ["<", moment]},
			["time", "log_type"],
			order_by="time desc",
			as_dict=True,
		)
		known = Reading(row.time, row.log_type or "") if row else None
		latest = self.latest.get(employee)
		if latest and latest.at < moment and (not known or latest.at > known.at):
			return latest
		return known

	# -- the run --------------------------------------------------------------
	def pending(self, names=None, limit=20000):
		filters = {"status": ["in", ["Pending", "Unmapped", "Failed"]]}
		if names:
			filters["name"] = ["in", names]
		rows = frappe.get_all(
			PUNCH,
			filters=filters,
			fields=["name", "status", "retry_count"],
			order_by="punch_time asc, creation asc",
			limit=limit,
		)
		return [r.name for r in rows if r.status != "Failed" or cint(r.retry_count) < self.max_retries]

	def run(self, names=None) -> dict:
		for position, name in enumerate(self.pending(names), start=1):
			self.process_one(frappe.get_doc(PUNCH, name))
			if position % 200 == 0:
				frappe.db.commit()
		frappe.db.commit()
		return self.tally

	def process_one(self, punch):
		savepoint = f"bp_{punch.name}".replace("-", "_")
		frappe.db.savepoint(savepoint)
		try:
			outcome, values = self._decide_and_store(punch)
		except Exception as trouble:
			frappe.db.rollback(save_point=savepoint)
			if not cint(punch.retry_count):
				# Only the first failure goes to the Error Log, with the traceback, so the
				# hourly retries do not flood it. The punch keeps the short message.
				frappe.log_error(
					title=f"Biometric Punch {punch.name} could not be processed",
					reference_doctype=PUNCH,
					reference_name=punch.name,
				)
			outcome = "Failed"
			values = {"error": str(trouble)[:1000], "retry_count": cint(punch.retry_count) + 1}
		values.update({"status": outcome, "processed_on": now_datetime()})
		frappe.db.set_value(PUNCH, punch.name, values, update_modified=True)
		self.tally[
			{
				"Processed": "processed",
				"Duplicate": "duplicates",
				"Unmapped": "unmapped",
				"Ignored": "ignored",
			}.get(outcome, "failed")
		] += 1
		return outcome

	def _decide_and_store(self, punch):
		employee = self.employee_for(punch.id_type, punch.biometric_user_id)
		if not employee:
			field = EMPLOYEE_FIELD.get(punch.id_type, "attendance_device_id")
			return "Unmapped", {
				"employee": None,
				"error": f"No Employee has {field} = {punch.biometric_user_id}",
			}
		base = {"employee": employee.name, "employee_name": employee.employee_name, "error": None}
		if employee.status != "Active":
			return "Ignored", {**base, "error": f"Employee {employee.name} is {employee.status}"}

		if punch.punch_type in BREAK_TYPES and not self.record_breaks:
			return "Ignored", {**base, "error": "Break punch (Settings: ignore breaks)"}

		existing = frappe.db.get_value(
			CHECKIN, {"employee": employee.name, "time": punch.punch_time}, ["name", "log_type"], as_dict=True
		)
		if existing:
			self.latest[employee.name] = Reading(punch.punch_time, existing.log_type or "")
			return "Duplicate", {**base, "employee_checkin": existing.name}

		reported = (
			break_to_log_type(punch.punch_type) if punch.punch_type in BREAK_TYPES else punch.punch_type
		)
		rule = DirectionRule(self.device_mode(punch.device), self.repeat_window, self.open_shift_limit)
		direction = rule.decide(
			punch.punch_time, reported or "", self.previous_checkin(employee.name, punch.punch_time)
		)
		if direction == REPEAT:
			return "Ignored", {**base, "error": f"Repeated press within {self.repeat_window} minutes"}

		latitude, longitude = punch.latitude, punch.longitude
		if punch.device and not (latitude or longitude):
			latitude, longitude = self._device_coords.get(punch.device, (None, None))

		checkin = frappe.get_doc(
			{
				"doctype": CHECKIN,
				"employee": employee.name,
				"time": punch.punch_time,
				"log_type": direction or None,
				"device_id": punch.device or punch.external_device_id or punch.source,
				"latitude": latitude or None,
				"longitude": longitude or None,
				"b4m_biometric_punch": punch.name,
				"b4m_source": punch.source,
			}
		)
		checkin.flags.ignore_permissions = True
		checkin.insert()
		self.latest[employee.name] = Reading(punch.punch_time, direction)
		self.days.add((employee.name, getdate(punch.punch_time)))
		return "Processed", {**base, "log_type": direction or None, "employee_checkin": checkin.name}


def process_pending(names=None, run=None) -> dict:
	processor = Processor()
	tally = processor.run(names)
	if processor.days:
		# check-ins for days HRMS already marked Absent: mark those days again
		from .attendance import reprocess_absent_days

		reprocess_absent_days(processor.days)
	if run:
		run.count(
			created=tally["processed"],
			duplicates=tally["duplicates"],
			failed=tally["failed"],
			skipped=tally["ignored"] + tally["unmapped"],
		)
		run.line(
			"Check-ins: {processed} created, {duplicates} already existed, {unmapped} unmapped, "
			"{ignored} ignored, {failed} failed".format(**tally)
		)
	notify()
	return tally


def notify():
	try:
		frappe.publish_realtime(REALTIME_EVENT, {"at": str(now_datetime())}, after_commit=True)
	except Exception:
		pass
