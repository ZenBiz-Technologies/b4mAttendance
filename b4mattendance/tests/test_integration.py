"""End-to-end tests against a site, with the central API mocked.

    bench --site <site> run-tests --app b4mattendance --module b4mattendance.tests.test_integration
or, on a site without allow_tests:
    bench --site <site> execute b4mattendance.tests.test_integration.run

The engine commits as it goes (it is built for background jobs), so the
fixtures are removed explicitly in tearDown instead of by rollback.
"""

import unittest
from datetime import datetime
from unittest.mock import patch

import frappe
from frappe.utils import get_system_timezone

from b4mattendance.biometric import collector, employee_sync
from b4mattendance.biometric.normalize import ID_DEVICE, SOURCE_WEBHOOK, generic_punch, to_local_naive
from b4mattendance.biometric.processor import ingest, process_pending

SBID = "SBXB4MTEST1"
DEVICE_ID = "B4MT-9001"


class FakeResponse:
	def __init__(self, status_code=200, body=None):
		self.status_code = status_code
		self._body = body
		self.headers = {}
		self.reason = "OK" if status_code < 400 else "Error"

	def json(self):
		return self._body


def salarybox_page(*_args, **kwargs):
	params = dict(kwargs.get("params") or [])
	if params.get("page", 1) != 1:
		return FakeResponse(404, {"message": "Invalid page.", "status": False})
	return FakeResponse(
		200,
		{
			"data": [
				{
					"date": "2026-11-30",
					"employees": [
						{
							"salarybox_id": SBID,
							"punches": [
								{"type": "IN", "time": "2026-11-30T03:30:00Z", "timezone": "Asia/Kolkata"},
								{
									"type": "BREAK_START",
									"time": "2026-11-30T07:30:00Z",
									"timezone": "Asia/Kolkata",
								},
								{"type": "OUT", "time": "2026-11-30T12:30:00Z", "timezone": "Asia/Kolkata"},
							],
						},
						{
							"salarybox_id": "SBXNOBODY01",
							"punches": [
								{"type": "IN", "time": "2026-11-30T04:00:00Z", "timezone": "Asia/Kolkata"}
							],
						},
					],
				}
			],
			"message": "Success",
			"status": True,
			"count": 2,
			"prev": None,
			"next": None,
		},
	)


class TestBiometricIntegration(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		frappe.set_user("Administrator")
		cls._started = frappe.utils.now_datetime()
		cls._saved = frappe.get_single("Biometric Integration Settings").as_dict()
		settings = frappe.get_single("Biometric Integration Settings")
		settings.update(
			{
				"enabled": 1,
				"collection_mode": "Central API",
				"central_provider": "SalaryBox",
				"api_key": "test-key",
				"break_punch_handling": "Ignore",
				"push_employees_to_central": 0,
				"push_employees_to_devices": 0,
				"repeat_window_minutes": 2,
				"open_shift_limit_hours": 14,
			}
		)
		settings.save()
		company = frappe.get_all("Company", pluck="name", limit=1)[0]
		if not frappe.db.exists("Gender", "Female"):
			frappe.get_doc({"doctype": "Gender", "gender": "Female"}).insert(ignore_permissions=True)
		cls.employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "Bfourm",
				"last_name": "Tester",
				"gender": "Female",
				"date_of_birth": "1995-01-01",
				"date_of_joining": "2024-01-01",
				"company": company,
				"status": "Active",
				"attendance_device_id": DEVICE_ID,
				"b4m_salarybox_id": SBID,
				"cell_number": "+91 98765 43210",
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		emp = cls.employee.name
		frappe.db.delete("Employee Checkin", {"employee": emp})
		frappe.db.delete(
			"Biometric Punch", {"biometric_user_id": ["in", [SBID, DEVICE_ID, "SBXNOBODY01", "NOBODY-77"]]}
		)
		frappe.db.delete("Biometric Sync Log", {"started_on": [">=", cls._started]})
		frappe.delete_doc("Employee", emp, force=True, ignore_permissions=True)
		settings = frappe.get_single("Biometric Integration Settings")
		for key in (
			"enabled",
			"collection_mode",
			"central_provider",
			"break_punch_handling",
			"push_employees_to_central",
			"push_employees_to_devices",
			"last_central_sync",
			"last_central_status",
		):
			settings.set(key, cls._saved.get(key))
		settings.flags.ignore_mandatory = True
		settings.flags.ignore_validate = True
		settings.save()
		frappe.db.commit()

	def checkins(self):
		return frappe.get_all(
			"Employee Checkin",
			filters={"employee": self.employee.name},
			fields=["time", "log_type", "b4m_source"],
			order_by="time",
		)

	def test_1_salarybox_pull_creates_checkins_and_is_idempotent(self):
		with patch("requests.Session.request", side_effect=salarybox_page):
			collector.pull_central(from_date="2026-11-30", to_date="2026-11-30")
		process_pending()
		rows = self.checkins()
		tz = get_system_timezone()
		self.assertEqual([r.log_type for r in rows], ["IN", "OUT"])  # break ignored
		self.assertEqual(rows[0].time, to_local_naive("2026-11-30T03:30:00Z", tz))
		self.assertEqual(rows[0].b4m_source, "Central API")
		self.assertEqual(
			frappe.db.get_value("Biometric Punch", {"biometric_user_id": "SBXNOBODY01"}, "status"), "Unmapped"
		)
		self.assertEqual(
			frappe.db.get_value(
				"Biometric Punch", {"biometric_user_id": SBID, "punch_type": "BREAK_START"}, "status"
			),
			"Ignored",
		)

		with patch("requests.Session.request", side_effect=salarybox_page):
			run = collector.pull_central(from_date="2026-11-30", to_date="2026-11-30")
		self.assertEqual(run.counts["duplicates"], 4)
		process_pending()
		self.assertEqual(len(self.checkins()), 2)

	def test_2_device_style_punches_alternate_and_skip_repeats(self):
		tz = get_system_timezone()
		rows = [
			{"employee_id": DEVICE_ID, "device_id": "GATE-1", "punch_datetime": "2026-12-01 08:00:00"},
			{
				"employee_id": DEVICE_ID,
				"device_id": "GATE-1",
				"punch_datetime": "2026-12-01 08:01:00",
			},  # repeat
			{"employee_id": DEVICE_ID, "device_id": "GATE-2", "punch_datetime": "2026-12-01 17:00:00"},
			{"employee_id": "NOBODY-77", "device_id": "GATE-2", "punch_datetime": "2026-12-01 17:05:00"},
		]
		stored = ingest([generic_punch(r, tz, SOURCE_WEBHOOK, ID_DEVICE) for r in rows])
		self.assertEqual(stored["created"], 4)
		tally = process_pending()
		self.assertGreaterEqual(tally["ignored"], 1)
		day = [r for r in self.checkins() if r.time.date() == datetime(2026, 12, 1).date()]
		self.assertEqual([(r.time.hour, r.log_type) for r in day], [(8, "IN"), (17, "OUT")])

		again = ingest([generic_punch(r, tz, SOURCE_WEBHOOK, ID_DEVICE) for r in rows])
		self.assertEqual(again["created"], 0)

	def test_2b_resync_fills_only_missing_checkins(self):
		"""A back-dated re-sync re-processes Failed punches and deleted check-ins only."""
		with patch("requests.Session.request", side_effect=salarybox_page):
			collector.pull_central(from_date="2026-11-30", to_date="2026-11-30")
		process_pending()
		filters = {"biometric_user_id": SBID, "punch_type": ["in", ["IN", "OUT"]]}
		punch_in, punch_out = frappe.get_all(
			"Biometric Punch", filters=filters, fields=["name", "employee_checkin"], order_by="punch_time"
		)
		# OUT failed and used up its retries; IN's check-in was deleted by hand
		frappe.db.set_value("Employee Checkin", punch_out.employee_checkin, "b4m_biometric_punch", None)
		frappe.delete_doc("Employee Checkin", punch_out.employee_checkin, force=True, ignore_permissions=True)
		frappe.db.set_value(
			"Biometric Punch",
			punch_out.name,
			{"status": "Failed", "retry_count": 5, "employee_checkin": None, "error": "boom"},
		)
		frappe.delete_doc("Employee Checkin", punch_in.employee_checkin, force=True, ignore_permissions=True)
		frappe.db.commit()
		self.assertEqual(len([r for r in self.checkins() if r.time.date().day == 30]), 0)

		with patch("requests.Session.request", side_effect=salarybox_page):
			run = collector.pull_central(from_date="2026-11-30", to_date="2026-11-30")
		self.assertTrue(any("2 without a check-in queued again" in line for line in run.lines))
		process_pending()
		day = [r for r in self.checkins() if r.time.date().day == 30]
		self.assertEqual([r.log_type for r in day], ["IN", "OUT"])

		# a further re-sync changes nothing
		with patch("requests.Session.request", side_effect=salarybox_page):
			run = collector.pull_central(from_date="2026-11-30", to_date="2026-11-30")
		self.assertFalse(any("queued again" in line for line in run.lines))
		process_pending()
		self.assertEqual(len([r for r in self.checkins() if r.time.date().day == 30]), 2)

	def test_2c_late_punches_turn_absent_into_present(self):
		"""HRMS marked a day Absent; punches (or HR's manual check-out) come later."""
		from b4mattendance.biometric import attendance

		shift = "B4M Test Shift"
		if not frappe.db.exists("Shift Type", shift):
			frappe.get_doc(
				{
					"doctype": "Shift Type",
					"name": shift,
					"start_time": "09:00:00",
					"end_time": "18:00:00",
					"enable_auto_attendance": 1,
					"determine_check_in_and_check_out": "Alternating entries as IN and OUT during the same shift",
					"working_hours_calculation_based_on": "First Check-in and Last Check-out",
					"begin_check_in_before_shift_start_time": 60,
					"allow_check_out_after_shift_end_time": 60,
					"working_hours_threshold_for_half_day": 4,
					"working_hours_threshold_for_absent": 2,
					"process_attendance_after": "2026-12-03",
					"last_sync_of_checkin": "2026-12-05 23:00:00",
				}
			).insert(ignore_permissions=True)
		emp = self.employee.name
		frappe.db.set_value("Employee", emp, "default_shift", shift)
		absent = frappe.get_doc(
			{
				"doctype": "Attendance",
				"employee": emp,
				"attendance_date": "2026-12-04",
				"status": "Absent",
				"shift": shift,
			}
		)
		absent.insert(ignore_permissions=True)
		absent.submit()
		frappe.db.commit()
		try:
			tz = get_system_timezone()
			rows = [
				{"employee_id": DEVICE_ID, "device_id": "GATE-1", "punch_datetime": "2026-12-04 09:02:00"},
				{"employee_id": DEVICE_ID, "device_id": "GATE-1", "punch_datetime": "2026-12-04 18:05:00"},
			]
			ingest([generic_punch(r, tz, SOURCE_WEBHOOK, ID_DEVICE) for r in rows])
			queued = []
			with patch("frappe.enqueue", side_effect=lambda *a, **k: queued.append(k)):
				process_pending()
			job = next(k for k in queued if k.get("employee") == emp)
			self.assertEqual((str(job["from_date"]), str(job["to_date"])), ("2026-12-04", "2026-12-04"))

			attendance.run_reprocess(job["from_date"], job["to_date"], emp)
			self.assertEqual(frappe.db.get_value("Attendance", absent.name, "docstatus"), 2)
			day = frappe.get_all(
				"Attendance",
				filters={"employee": emp, "attendance_date": "2026-12-04", "docstatus": 1},
				fields=["name", "status", "working_hours"],
			)
			self.assertEqual(len(day), 1)
			self.assertEqual(day[0].status, "Present")
			self.assertGreater(day[0].working_hours, 8)

			# HR adds a missed check-out by hand on a day HRMS marked Half Day
			frappe.get_doc(
				{
					"doctype": "Employee Checkin",
					"employee": emp,
					"time": "2026-12-05 09:00:00",
					"log_type": "IN",
				}
			).insert(ignore_permissions=True)
			frappe.get_doc(
				{
					"doctype": "Employee Checkin",
					"employee": emp,
					"time": "2026-12-05 12:00:00",
					"log_type": "OUT",
				}
			).insert(ignore_permissions=True)
			attendance.run_reprocess("2026-12-05", "2026-12-05", emp)
			self.assertEqual(
				frappe.db.get_value(
					"Attendance", {"employee": emp, "attendance_date": "2026-12-05", "docstatus": 1}, "status"
				),
				"Half Day",
			)
			frappe.get_doc(
				{
					"doctype": "Employee Checkin",
					"employee": emp,
					"time": "2026-12-05 18:00:00",
					"log_type": "OUT",
				}
			).insert(ignore_permissions=True)
			tally = attendance.run_reprocess("2026-12-05", "2026-12-05", emp)
			self.assertEqual(tally["attendance_cancelled"], 1)
			self.assertEqual(
				frappe.db.get_value(
					"Attendance", {"employee": emp, "attendance_date": "2026-12-05", "docstatus": 1}, "status"
				),
				"Present",
			)
		finally:
			frappe.db.set_value("Employee", emp, "default_shift", None)
			for name in frappe.get_all("Attendance", {"employee": emp}, pluck="name"):
				frappe.db.set_value("Employee Checkin", {"attendance": name}, "attendance", None)
				frappe.db.delete("Attendance", {"name": name})
			frappe.db.delete("Employee Checkin", {"employee": emp, "time": ["like", "2026-12-0%"]})
			frappe.db.delete("Shift Type", shift)
			frappe.db.commit()

	def test_3_unmapped_punch_resolves_after_mapping(self):
		frappe.db.set_value("Employee", self.employee.name, "b4m_salarybox_id", "SBXNOBODY01")
		frappe.db.commit()
		try:
			process_pending()
			status = frappe.db.get_value("Biometric Punch", {"biometric_user_id": "SBXNOBODY01"}, "status")
			self.assertIn(status, ("Processed", "Ignored"))
		finally:
			frappe.db.set_value("Employee", self.employee.name, "b4m_salarybox_id", SBID)
			frappe.db.commit()

	def test_4_employee_push_payload_and_create(self):
		settings = frappe.get_single("Biometric Integration Settings")
		emp = frappe.get_doc("Employee", self.employee.name)
		payload = employee_sync.staff_payload(emp, settings)
		self.assertEqual(payload["phone_number"], "9876543210")
		self.assertEqual(payload["name"], "Bfourm Tester")

		frappe.db.set_value("Employee", emp.name, "b4m_salarybox_id", None)
		emp.reload()
		calls = []

		def fake(method, url, **kwargs):
			calls.append((method, url, kwargs.get("json")))
			return FakeResponse(
				201,
				{
					"message": "Staff added successfully",
					"status": True,
					"data": {"salarybox_id": "SBXNEW0001", "is_active": True},
				},
			)

		with patch("requests.Session.request", side_effect=fake):
			status = employee_sync.push_to_central(emp, settings)
		self.assertEqual(status, "Success")
		self.assertEqual(calls[0][0], "POST")
		self.assertTrue(calls[0][1].endswith("/staff/"))
		self.assertNotIn("attendance_device_id", calls[0][2])  # only SalaryBox fields are sent
		self.assertEqual(frappe.db.get_value("Employee", emp.name, "b4m_salarybox_id"), "SBXNEW0001")
		frappe.db.set_value("Employee", emp.name, "b4m_salarybox_id", SBID)
		frappe.db.commit()


def run():
	suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBiometricIntegration)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	if not result.wasSuccessful():
		raise SystemExit(1)
