"""SalaryBox customer API (https://docs.salarybox.in).

Base URL https://api.salaryboxapp.com/v2/customer/v1, header
``Authorization: Api-Key <key>``.

- GET  /attendance/time-entry  List Punches (<= 60 days, page/page_size<=500)
- POST /staff/                 Add Staff  -> data.salarybox_id
- PUT  /staff/                 Update Staff (salarybox_id in body, partial)

The API has no endpoint to deactivate staff; that has to be done in the
SalaryBox app, so a deactivation is reported as skipped with the reason.
"""

from datetime import date

from ..normalize import salarybox_punches
from .base import CentralProvider, ProviderError, StaffPushResult

PAGE_SIZE = 500
SALARYBOX_FIELDS = frozenset(
	{
		"name",
		"phone_number",
		"dial_code",
		"branch_names",
		"department_names",
		"employee_id",
		"job_title",
		"joining_date",
		"date_of_birth",
		"email",
		"personal_email",
		"current_address",
		"permanent_address",
		"gender",
		"blood_group",
		"notify_staff",
	}
)
MAX_PAGES = 1000


class SalaryBoxProvider(CentralProvider):
	max_window_days = 59  # the API allows end_date at most 60 days after start_date

	def auth_headers(self):
		return {"Authorization": f"Api-Key {self.config.api_key}"}

	def test_connection(self):
		# The same endpoint the sync reads, for one day and one row, so a pass here
		# means the sync can read punches too.
		today = date.today().isoformat()
		params = {"start_date": today, "end_date": today, "page": 1, "page_size": 1}
		try:
			self.request("GET", "/attendance/time-entry", params=params)
		except ProviderError as trouble:
			# SalaryBox answers "Invalid page." (404, JSON) when there is nothing to list:
			# the key and URL are right. A 404 without that body means a wrong URL.
			message = (trouble.details or {}).get("message") if isinstance(trouble.details, dict) else None
			if trouble.status_code != 404 or not message:
				raise
		return f"Connected to SalaryBox at {self.config.base_url}."

	def fetch_punches(self, start: date, end: date):
		page = 1
		while page <= MAX_PAGES:
			params = [
				("start_date", start.isoformat()),
				("end_date", end.isoformat()),
				("page", page),
				("page_size", PAGE_SIZE),
			]
			params += [("branch_names", branch) for branch in self.config.branch_filter]
			try:
				body = self.request("GET", "/attendance/time-entry", params=params)
			except ProviderError as trouble:
				# "Invalid page." (404 with a JSON message): past the last page, or no
				# punches at all on page 1. A bare 404 is a wrong URL and is raised.
				said = trouble.details.get("message") if isinstance(trouble.details, dict) else None
				if trouble.status_code == 404 and (page > 1 or said):
					return
				raise
			yield from salarybox_punches(body or {}, self.config.system_tz)
			if not (body or {}).get("next") or not (body or {}).get("data"):
				return
			page += 1

	def push_staff(self, staff, external_id, active):
		if not active:
			return StaffPushResult(
				external_id,
				"skipped",
				"SalaryBox's API cannot deactivate staff. Deactivate this person in the SalaryBox app.",
			)
		# Only SalaryBox's own fields; empty values are dropped because the API
		# cannot clear a field and rejects unknown keys.
		payload = {
			key: value
			for key, value in staff.items()
			if key in SALARYBOX_FIELDS and value not in (None, "", [])
		}
		if external_id:
			if not staff.get("phone_changed"):
				# Changing the number changes the staff member's login; only send it
				# when it really changed in ERPNext.
				payload.pop("phone_number", None)
				payload.pop("dial_code", None)
			payload.pop("notify_staff", None)
			payload["salarybox_id"] = external_id
			if len(payload) < 2:
				return StaffPushResult(external_id, "skipped", "Nothing to update.")
			body = self.request("PUT", "/staff/", json=payload)
			fields = ((body or {}).get("data") or {}).get("updated_fields") or []
			return StaffPushResult(external_id, "updated", f"Updated: {', '.join(fields) or 'no changes'}")

		for required in ("name", "phone_number"):
			if not payload.get(required):
				raise ProviderError(f"SalaryBox needs a {required.replace('_', ' ')} to add staff.")
		body = self.request("POST", "/staff/", json=payload)
		new_id = ((body or {}).get("data") or {}).get("salarybox_id")
		if not new_id:
			raise ProviderError("SalaryBox accepted the staff member but returned no salarybox_id.")
		return StaffPushResult(new_id, "created", f"Created SalaryBox staff {new_id}")
