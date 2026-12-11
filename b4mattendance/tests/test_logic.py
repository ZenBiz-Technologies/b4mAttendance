"""Pure-logic tests: run with `python -m unittest b4mattendance.tests.test_logic`
from apps/b4mattendance (no site needed)."""

import unittest
from datetime import date, datetime, timedelta

from b4mattendance.biometric.normalize import (
	ID_DEVICE,
	ID_SALARYBOX,
	SOURCE_CENTRAL,
	SOURCE_DEVICE,
	SOURCE_WEBHOOK,
	NormalizedPunch,
	clean_person_name,
	clean_phone,
	date_windows,
	generic_punch,
	normalize_type,
	salarybox_base_url,
	salarybox_punches,
	to_local_naive,
)
from b4mattendance.biometric.punch_rules import REPEAT, DirectionRule, Reading, zk_state_to_type

T = datetime(2026, 12, 2, 9, 0, 0)

SALARYBOX_PAGE = {
	"data": [
		{
			"date": "2026-06-05",
			"employees": [
				{
					"salarybox_id": "SBXDFJHVMA",
					"punches": [
						{
							"type": "IN",
							"time": "2026-06-05T03:30:00Z",
							"timezone": "Asia/Kolkata",
							"address": None,
							"branch_name": None,
							"shift_name": "Day Shift",
							"break_name": None,
						},
						{
							"type": "BREAK_START",
							"time": "2026-06-05T08:00:00+05:30",
							"timezone": "Asia/Kolkata",
							"address": None,
							"branch_name": "HQ",
							"shift_name": None,
							"break_name": "Lunch",
						},
					],
				}
			],
		}
	],
	"message": "Success",
	"status": True,
	"count": 1,
	"prev": None,
	"next": None,
}


class DirectionRuleTests(unittest.TestCase):
	def test_first_punch_is_arrival(self):
		self.assertEqual(DirectionRule().decide(T, "", None), "IN")

	def test_alternates(self):
		self.assertEqual(DirectionRule().decide(T, "", Reading(T - timedelta(hours=8), "IN")), "OUT")
		self.assertEqual(DirectionRule().decide(T, "", Reading(T - timedelta(hours=8), "OUT")), "IN")

	def test_repeat_press_ignored(self):
		self.assertEqual(DirectionRule().decide(T, "", Reading(T - timedelta(minutes=1), "IN")), REPEAT)

	def test_reported_direction_wins_over_inference(self):
		self.assertEqual(DirectionRule().decide(T, "IN", Reading(T - timedelta(hours=3), "IN")), "IN")

	def test_quick_in_then_out_reported_is_kept(self):
		self.assertEqual(DirectionRule().decide(T, "OUT", Reading(T - timedelta(minutes=1), "IN")), "OUT")

	def test_forgotten_out_starts_new_day(self):
		self.assertEqual(DirectionRule().decide(T, "", Reading(T - timedelta(hours=20), "IN")), "IN")

	def test_forced_device_modes(self):
		self.assertEqual(DirectionRule("IN").decide(T, "OUT", None), "IN")
		self.assertEqual(DirectionRule("OUT").decide(T, "", None), "OUT")
		self.assertEqual(DirectionRule("None").decide(T, "IN", None), "")

	def test_zk_states(self):
		self.assertEqual(zk_state_to_type(0), "IN")
		self.assertEqual(zk_state_to_type(5), "OUT")
		self.assertEqual(zk_state_to_type(255), "")
		self.assertEqual(zk_state_to_type(None), "")


class NormalizeTests(unittest.TestCase):
	def test_utc_to_system_zone(self):
		self.assertEqual(to_local_naive("2026-06-05T03:30:00Z", "Asia/Kolkata"), datetime(2026, 6, 5, 9, 0))

	def test_naive_in_other_zone(self):
		self.assertEqual(
			to_local_naive("2026-06-05 09:00:00", "Asia/Dubai", "Asia/Kolkata"), datetime(2026, 6, 5, 7, 30)
		)

	def test_naive_in_system_zone(self):
		self.assertEqual(to_local_naive("2026-06-05 09:00:00", "Asia/Kolkata"), datetime(2026, 6, 5, 9, 0))

	def test_salarybox_page(self):
		punches = list(salarybox_punches(SALARYBOX_PAGE, "Asia/Kolkata"))
		self.assertEqual(len(punches), 2)
		self.assertEqual(punches[0].punch_time, datetime(2026, 6, 5, 9, 0))
		self.assertEqual(punches[0].id_type, ID_SALARYBOX)
		self.assertEqual(punches[1].punch_type, "BREAK_START")
		self.assertEqual(punches[1].external_device_id, "HQ")
		self.assertTrue(punches[0].source_key.startswith("SBX:SBXDFJHVMA:20260605090000:IN"))

	def test_webhook_and_pull_share_key(self):
		row = {
			"employee_id": "EMP-0001",
			"device_id": "BRANCH01-BIO01",
			"punch_datetime": "2026-12-02 09:05:12",
			"punch_type": "IN",
		}
		a = generic_punch(row, "Asia/Kolkata", SOURCE_WEBHOOK, ID_DEVICE)
		b = generic_punch(row, "Asia/Kolkata", SOURCE_CENTRAL, ID_DEVICE)
		self.assertEqual(a.source_key, b.source_key)

	def test_generic_requires_fields(self):
		with self.assertRaises(ValueError):
			generic_punch({"device_id": "x"}, "Asia/Kolkata", SOURCE_CENTRAL, ID_DEVICE)

	def test_device_key(self):
		p = NormalizedPunch(SOURCE_DEVICE, "1001", ID_DEVICE, T, device="front")
		self.assertEqual(p.source_key, "DEV:front:1001:20261202090000")

	def test_types(self):
		self.assertEqual(normalize_type("check-in"), "IN")
		self.assertEqual(normalize_type("break start"), "BREAK_START")
		self.assertEqual(normalize_type("weird"), "")

	def test_windows_respect_limit(self):
		windows = list(date_windows(date(2026, 1, 1), date(2026, 4, 30), 59))
		self.assertEqual(windows[0], (date(2026, 1, 1), date(2026, 3, 1)))
		self.assertEqual(windows[-1][1], date(2026, 4, 30))
		for start, end in windows:
			self.assertLessEqual((end - start).days, 59)

	def test_clean_name_and_phone(self):
		self.assertEqual(clean_person_name("Asha K. (HR) 2"), "Asha K. HR")
		self.assertEqual(clean_phone("+91 98765-43210"), "9876543210")
		self.assertEqual(clean_phone("09876543210"), "9876543210")
		self.assertEqual(clean_phone("0091 9876543210"), "9876543210")


class SalaryBoxBaseUrlTests(unittest.TestCase):
	root = "https://api.salaryboxapp.com/v2/customer/v1"

	def test_endpoint_pasted_with_the_root_is_cut_off(self):
		self.assertEqual(salarybox_base_url(self.root + "/attendance/time-entry"), self.root)
		self.assertEqual(salarybox_base_url(self.root + "/staff/"), self.root)

	def test_root_is_kept(self):
		self.assertEqual(salarybox_base_url(self.root + "/"), self.root)
		self.assertEqual(salarybox_base_url("  " + self.root), self.root)

	def test_other_urls_and_blank(self):
		self.assertEqual(
			salarybox_base_url("https://sandbox.example.com/api"), "https://sandbox.example.com/api"
		)
		self.assertEqual(salarybox_base_url(None), "")


class SalaryBoxNotFoundTests(unittest.TestCase):
	"""A bare 404 is a wrong URL; SalaryBox's JSON 404 ("Invalid page.") means no rows."""

	def provider(self, error):
		from unittest import mock

		from b4mattendance.biometric.providers.base import ProviderConfig
		from b4mattendance.biometric.providers.salarybox import SalaryBoxProvider

		config = ProviderConfig(
			provider="SalaryBox",
			base_url="https://api.salaryboxapp.com/v2/customer/v1",
			api_key="k",
			system_tz="UTC",
		)
		provider = SalaryBoxProvider(config)
		provider.request = mock.Mock(side_effect=error)
		return provider

	def wrong_url(self):
		from b4mattendance.biometric.providers.base import ProviderError

		return ProviderError("GET returned HTTP 404: Not Found", status_code=404, details=None)

	def no_rows(self):
		from b4mattendance.biometric.providers.base import ProviderError

		return ProviderError("Invalid page.", status_code=404, details={"message": "Invalid page."})

	def test_wrong_url_fails_the_sync_and_the_test(self):
		from b4mattendance.biometric.providers.base import ProviderError

		with self.assertRaises(ProviderError):
			list(self.provider(self.wrong_url()).fetch_punches(date(2026, 12, 1), date(2026, 12, 2)))
		with self.assertRaises(ProviderError):
			self.provider(self.wrong_url()).test_connection()

	def test_no_punches_is_not_an_error(self):
		self.assertEqual(
			list(self.provider(self.no_rows()).fetch_punches(date(2026, 12, 1), date(2026, 12, 2))), []
		)
		self.assertIn("Connected", self.provider(self.no_rows()).test_connection())


if __name__ == "__main__":
	unittest.main()
