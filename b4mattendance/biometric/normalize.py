"""One common shape for a punch, whatever it came from.

Pure Python (no Frappe) so parsing and keying can be unit tested directly.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

# Biometric Punch.id_type values: which Employee field the identifier matches.
ID_DEVICE = "Attendance Device ID"
ID_SALARYBOX = "SalaryBox ID"
ID_EMPLOYEE = "Employee ID"

SOURCE_DEVICE = "Device"
SOURCE_CENTRAL = "Central API"
SOURCE_WEBHOOK = "Webhook"

VALID_TYPES = ("IN", "OUT", "BREAK_START", "BREAK_END")


@dataclass
class NormalizedPunch:
	source: str
	identifier: str  # the person's id in the source system
	id_type: str
	punch_time: datetime  # naive, in the site's system time zone
	punch_type: str = ""  # IN / OUT / BREAK_START / BREAK_END / ""
	device: str | None = None  # Biometric Device name, for direct devices
	external_device_id: str | None = None  # device id as the central app names it
	external_id: str | None = None  # the source's own unique punch id, if any
	latitude: float | None = None
	longitude: float | None = None
	raw: dict = field(default_factory=dict)

	@property
	def source_key(self) -> str:
		"""Composite key that makes the same punch collide however often it is read.

		Webhook and API pulls of the same central punch share a prefix on purpose,
		so a punch pushed by webhook and later pulled again is still one punch.
		"""
		stamp = self.punch_time.strftime("%Y%m%d%H%M%S")
		if self.source == SOURCE_DEVICE:
			key = f"DEV:{self.device}:{self.identifier}:{stamp}"
		elif self.external_id:
			key = f"EXT:{self.external_id}"
		elif self.id_type == ID_SALARYBOX:
			key = f"SBX:{self.identifier}:{stamp}:{self.punch_type}"
		else:
			key = f"API:{self.identifier}:{self.external_device_id or ''}:{stamp}:{self.punch_type}"
		return key[:140]


def normalize_type(value) -> str:
	value = (str(value or "")).strip().upper().replace(" ", "_").replace("-", "_")
	aliases = {
		"CHECKIN": "IN",
		"CHECK_IN": "IN",
		"CHECKOUT": "OUT",
		"CHECK_OUT": "OUT",
		"0": "IN",
		"1": "OUT",
	}
	value = aliases.get(value, value)
	return value if value in VALID_TYPES else ""


def to_local_naive(value, system_tz: str, source_tz: str | None = None) -> datetime:
	"""Parse a timestamp and express it as a naive datetime in the system zone.

	Aware values (``Z`` or ``+05:30``) are converted. Naive values are taken to be
	in ``source_tz`` when given, otherwise already in the system zone.
	"""
	if isinstance(value, datetime):
		moment = value
	else:
		text = str(value).strip().replace(" ", "T", 1)
		if text.endswith("Z"):
			text = text[:-1] + "+00:00"
		moment = datetime.fromisoformat(text)

	target = ZoneInfo(system_tz)
	if moment.tzinfo is None:
		if source_tz and source_tz != system_tz:
			moment = moment.replace(tzinfo=ZoneInfo(source_tz))
		else:
			return moment.replace(microsecond=0)
	return moment.astimezone(target).replace(tzinfo=None, microsecond=0)


def date_windows(start: date, end: date, max_days: int = 59):
	"""Split [start, end] into inclusive windows no longer than max_days apart."""
	cursor = start
	while cursor <= end:
		stop = min(end, cursor + timedelta(days=max_days))
		yield cursor, stop
		cursor = stop + timedelta(days=1)


def salarybox_punches(payload: dict, system_tz: str):
	"""Flatten one List Punches page into NormalizedPunch records."""
	for day in payload.get("data") or []:
		for person in day.get("employees") or []:
			sbid = str(person.get("salarybox_id") or "").strip()
			if not sbid:
				continue
			for punch in person.get("punches") or []:
				if not punch.get("time"):
					continue
				yield NormalizedPunch(
					source=SOURCE_CENTRAL,
					identifier=sbid,
					id_type=ID_SALARYBOX,
					punch_time=to_local_naive(punch["time"], system_tz, punch.get("timezone")),
					punch_type=normalize_type(punch.get("type")),
					external_device_id=punch.get("branch_name"),
					raw={"date": day.get("date"), "salarybox_id": sbid, **punch},
				)


def generic_punch(row: dict, system_tz: str, source: str, id_type: str, source_tz: str | None = None):
	"""Build a punch from the proposal's illustrative payload.

	``{"employee_id", "device_id", "punch_datetime", "punch_type"}``, with a few
	common aliases accepted so a vendor's near-miss field names still work.
	"""
	identifier = row.get("employee_id") or row.get("user_id") or row.get("biometric_id")
	moment = row.get("punch_datetime") or row.get("timestamp") or row.get("time")
	if not identifier or not moment:
		raise ValueError("a punch needs employee_id and punch_datetime")
	return NormalizedPunch(
		source=source,
		identifier=str(identifier).strip(),
		id_type=id_type,
		punch_time=to_local_naive(moment, system_tz, row.get("timezone") or source_tz),
		punch_type=normalize_type(row.get("punch_type") or row.get("type")),
		external_device_id=row.get("device_id"),
		external_id=str(row["punch_id"]) if row.get("punch_id") else None,
		latitude=row.get("latitude"),
		longitude=row.get("longitude"),
		raw=dict(row),
	)


# ---------------------------------------------------------------------------
# Employee field clean-up for SalaryBox's strict validation
# ---------------------------------------------------------------------------
def clean_person_name(name: str) -> str:
	"""SalaryBox accepts letters, spaces and dots, starting with a letter."""
	cleaned = re.sub(r"[^A-Za-z. ]+", " ", name or "")
	cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
	return cleaned[:150]


def clean_phone(number: str, dial_code: str = "91") -> str:
	"""Digits only, with the country code stripped when it is in front."""
	digits = re.sub(r"\D", "", number or "")
	if dial_code and digits.startswith("00" + dial_code):
		digits = digits[2 + len(dial_code) :]
	elif dial_code and digits.startswith(dial_code) and len(digits) > 10:
		digits = digits[len(dial_code) :]
	if dial_code == "91" and len(digits) == 11 and digits.startswith("0"):
		digits = digits[1:]
	return digits[:15]


def salarybox_base_url(url: str | None) -> str:
	"""The SalaryBox API root, even when an endpoint was pasted along with it.

	``https://api.salaryboxapp.com/v2/customer/v1/attendance/time-entry`` becomes
	``https://api.salaryboxapp.com/v2/customer/v1``; the app adds the endpoint itself.
	"""
	url = (url or "").strip().rstrip("/")
	root = re.search(r"/v\d+/customer/v\d+", url)
	return url[: root.end()] if root else url


def salarybox_gender(gender: str | None) -> str | None:
	if not gender:
		return None
	return gender if gender in ("Male", "Female") else "Others"
