"""A central attendance application that follows the proposal's REST contract.

    GET  {punches_path}?from_date=&to_date=&page=   -> list, or {"data": [...], "next": ...}
    POST {employees_path}                           create
    PUT  {employees_path}/{id}                      update
    POST {employees_path}/{id}/deactivate           deactivate
    GET  {status_path}                              connectivity check

Punch rows: {"employee_id", "device_id", "punch_datetime", "punch_type", "punch_id"?}
Employee payload: {"employee_id", "employee_name", "attendance_device_id", "branch", "status"}
"""

from datetime import date

from ..normalize import SOURCE_CENTRAL, generic_punch
from .base import CentralProvider, ProviderError, StaffPushResult

MAX_PAGES = 1000


class GenericRestProvider(CentralProvider):
	max_window_days = 30

	def auth_headers(self):
		scheme = (self.config.auth_scheme or "").strip()
		value = f"{scheme} {self.config.api_key}" if scheme else self.config.api_key
		return {self.config.auth_header or "Authorization": value}

	def test_connection(self):
		self.request("GET", self.config.status_path or self.config.punches_path)
		return "Connected to the central attendance API."

	def fetch_punches(self, start: date, end: date):
		page = 1
		while page <= MAX_PAGES:
			body = self.request(
				"GET",
				self.config.punches_path,
				params={"from_date": start.isoformat(), "to_date": end.isoformat(), "page": page},
			)
			rows = body if isinstance(body, list) else (body or {}).get("data") or []
			for row in rows:
				try:
					yield generic_punch(
						row, self.config.system_tz, SOURCE_CENTRAL, self.config.id_type, self.config.source_tz
					)
				except ValueError, TypeError:
					continue  # a malformed row is skipped, the rest of the page still counts
			if isinstance(body, list) or not body.get("next") or not rows:
				return
			page += 1

	def push_staff(self, staff, external_id, active):
		path = self.config.employees_path.rstrip("/")
		employee_id = external_id or staff.get("employee_id")
		payload = {
			"employee_id": staff.get("employee_id"),
			"employee_name": staff.get("name"),
			"attendance_device_id": staff.get("attendance_device_id"),
			"branch": (staff.get("branch_names") or [None])[0],
			"department": (staff.get("department_names") or [None])[0],
			"company": staff.get("company"),
			"status": "Active" if active else "Inactive",
		}
		if not active:
			if not external_id:
				return StaffPushResult(None, "skipped", "Never pushed, nothing to deactivate.")
			self.request("POST", f"{path}/{employee_id}/deactivate")
			return StaffPushResult(external_id, "deactivated", "Deactivated in the central application.")
		if external_id:
			self.request("PUT", f"{path}/{employee_id}", json=payload)
			return StaffPushResult(external_id, "updated", "Updated in the central application.")
		body = self.request("POST", path, json=payload)
		new_id = None
		if isinstance(body, dict):
			data = body.get("data") if isinstance(body.get("data"), dict) else body
			new_id = data.get("id") or data.get("employee_id")
		return StaffPushResult(str(new_id or employee_id), "created", "Created in the central application.")
