"""What every central attendance provider offers, and the HTTP plumbing they share."""

import time
from dataclasses import dataclass, field
from datetime import date

import requests

DEFAULT_TIMEOUT = 60
MAX_RATE_LIMIT_RETRIES = 3
MAX_RETRY_WAIT = 90


class ProviderError(Exception):
	"""A call to the central application failed. The message is safe to log:
	it never carries the API key."""

	def __init__(self, message, status_code=None, details=None):
		super().__init__(message)
		self.status_code = status_code
		self.details = details


@dataclass
class ProviderConfig:
	provider: str
	base_url: str
	api_key: str
	system_tz: str
	client_platform: str = "ERPNext"
	auth_header: str = "Authorization"
	auth_scheme: str = ""
	branch_filter: list = field(default_factory=list)
	id_type: str = "Attendance Device ID"  # generic provider: what employee_id means
	source_tz: str | None = None
	punches_path: str = "/attendance/punches"
	employees_path: str = "/employees"
	devices_path: str = "/devices"
	status_path: str = "/sync/status"


@dataclass
class StaffPushResult:
	external_id: str | None
	action: str  # created / updated / deactivated / skipped
	message: str = ""


class CentralProvider:
	"""Base class: subclasses implement the vendor-specific shape."""

	max_window_days = 59

	def __init__(self, config: ProviderConfig):
		if not config.base_url:
			raise ProviderError("The central API base URL is not set.")
		if not config.api_key:
			raise ProviderError("The central API key/token is not set.")
		self.config = config
		self.session = requests.Session()
		self.session.headers.update(self.auth_headers())
		self.session.headers["Accept"] = "application/json"
		if config.client_platform:
			self.session.headers["Client-Platform"] = config.client_platform

	# -- to implement -------------------------------------------------------
	def auth_headers(self) -> dict:
		raise NotImplementedError

	def fetch_punches(self, start: date, end: date):
		"""Yield NormalizedPunch records between two dates, inclusive."""
		raise NotImplementedError

	def push_staff(self, staff: dict, external_id: str | None, active: bool) -> StaffPushResult:
		raise NotImplementedError

	def test_connection(self) -> str:
		raise NotImplementedError

	# -- shared -------------------------------------------------------------
	def url(self, path: str) -> str:
		return self.config.base_url.rstrip("/") + "/" + path.lstrip("/")

	def request(self, method: str, path: str, *, params=None, json=None, ok=(200, 201)):
		"""One call, retried on 429 with the server's Retry-After."""
		for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
			try:
				response = self.session.request(
					method, self.url(path), params=params, json=json, timeout=DEFAULT_TIMEOUT
				)
			except requests.RequestException as trouble:
				raise ProviderError(f"Could not reach the central API: {type(trouble).__name__}: {trouble}")

			if response.status_code == 429 and attempt < MAX_RATE_LIMIT_RETRIES:
				wait = _retry_after(response)
				time.sleep(min(wait, MAX_RETRY_WAIT))
				continue
			break

		body = _json_or_none(response)
		if response.status_code not in ok:
			message = (body or {}).get("message") if isinstance(body, dict) else None
			errors = (body or {}).get("errors") if isinstance(body, dict) else None
			raise ProviderError(
				f"{method} {path} returned HTTP {response.status_code}: "
				f"{message or response.reason or 'error'}" + (f" {errors}" if errors else ""),
				status_code=response.status_code,
				details=body,
			)
		return body


def _retry_after(response) -> float:
	try:
		return float(response.headers.get("Retry-After") or 10)
	except ValueError:
		return 10.0


def _json_or_none(response):
	try:
		return response.json()
	except ValueError:
		return None
