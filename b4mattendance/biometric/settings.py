"""Reading Biometric Integration Settings into the shapes the engine needs."""

import frappe
from frappe.utils import cint, get_system_timezone

from .normalize import ID_DEVICE, ID_EMPLOYEE, salarybox_base_url
from .providers import ProviderConfig

SETTINGS = "Biometric Integration Settings"
MANAGER_ROLES = ("System Manager", "HR Manager")

SALARYBOX_DEFAULT_URL = "https://api.salaryboxapp.com/v2/customer/v1"


def get_settings():
	return frappe.get_single(SETTINGS)


def require_manager():
	if not set(MANAGER_ROLES) & set(frappe.get_roles()):
		frappe.throw(frappe._("Only a System Manager or HR Manager can do this."), frappe.PermissionError)


def central_enabled(settings=None) -> bool:
	settings = settings or get_settings()
	return bool(settings.enabled) and settings.collection_mode in ("Central API", "Both")


def devices_enabled(settings=None) -> bool:
	settings = settings or get_settings()
	return bool(settings.enabled) and settings.collection_mode in ("Direct Devices", "Both")


def provider_config(settings=None) -> ProviderConfig:
	settings = settings or get_settings()
	is_salarybox = settings.central_provider == "SalaryBox"
	return ProviderConfig(
		provider=settings.central_provider or "SalaryBox",
		base_url=(
			(salarybox_base_url(settings.api_base_url) or SALARYBOX_DEFAULT_URL)
			if is_salarybox
			else (settings.api_base_url or "").strip()
		),
		api_key=settings.get_password("api_key", raise_exception=False) or "",
		system_tz=get_system_timezone(),
		client_platform=settings.client_platform or "ERPNext",
		auth_header=settings.auth_header_name or "Authorization",
		auth_scheme=settings.auth_scheme if settings.auth_scheme is not None else "Bearer",
		branch_filter=[b.strip() for b in (settings.branch_filter or "").splitlines() if b.strip()],
		id_type=ID_EMPLOYEE if settings.generic_employee_key == ID_EMPLOYEE else ID_DEVICE,
		source_tz=settings.central_timezone or None,
		punches_path=settings.punches_path or "/attendance/punches",
		employees_path=settings.employees_path or "/employees",
		status_path=settings.status_path or "/sync/status",
	)


def rule_settings(settings=None) -> dict:
	settings = settings or get_settings()
	return {
		"repeat_window_minutes": cint(settings.repeat_window_minutes)
		if settings.repeat_window_minutes is not None
		else 2,
		"open_shift_limit_hours": cint(settings.open_shift_limit_hours) or 14,
	}
