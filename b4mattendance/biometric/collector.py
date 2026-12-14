"""One collection run: read every due source, then write check-ins.

Reading every source before processing anything is what lets a punch at the
front door and one at the back door be ordered correctly.
"""

from datetime import timedelta

import frappe
from frappe.utils import add_to_date, cint, get_datetime, getdate, now_datetime

from .normalize import ID_DEVICE, SOURCE_CENTRAL, SOURCE_DEVICE, NormalizedPunch, date_windows, to_local_naive
from .processor import ingest, notify, process_pending
from .providers import ProviderError, get_provider
from .settings import central_enabled, devices_enabled, get_settings, provider_config
from .sync_log import SyncRun
from .zk_device import DeviceUnreachable, read_punches

DEVICE = "Biometric Device"
LOCK_KEY = "b4m_biometric_collection_lock"
LOCK_SECONDS = 25 * 60
DEVICE_REREAD_MARGIN = timedelta(days=1)


# ---------------------------------------------------------------------------
# run guard: one collection at a time across all workers
# ---------------------------------------------------------------------------
def acquire_lock() -> bool:
	return bool(
		frappe.cache.set(
			frappe.cache.make_key(LOCK_KEY), now_datetime().isoformat(), nx=True, ex=LOCK_SECONDS
		)
	)


def release_lock():
	frappe.cache.delete(frappe.cache.make_key(LOCK_KEY))


def lock_holder():
	value = frappe.cache.get(frappe.cache.make_key(LOCK_KEY))
	return value.decode() if isinstance(value, bytes) else value


# ---------------------------------------------------------------------------
# central application
# ---------------------------------------------------------------------------
def central_due(settings) -> bool:
	if not central_enabled(settings):
		return False
	last = settings.last_central_sync
	interval = cint(settings.punch_sync_interval) or 15
	return not last or get_datetime(last) <= add_to_date(now_datetime(), minutes=-interval)


def pull_central(settings=None, from_date=None, to_date=None):
	settings = settings or get_settings()
	started = now_datetime()
	with SyncRun("Punch Pull", source=SOURCE_CENTRAL, swallow=True) as run:
		provider = get_provider(provider_config(settings))
		end = getdate(to_date) if to_date else getdate(started)
		if from_date:
			start = getdate(from_date)
		else:
			anchor = getdate(settings.last_central_sync) if settings.last_central_sync else end
			start = anchor - timedelta(
				days=cint(settings.lookback_days) if settings.lookback_days is not None else 2
			)
			if settings.initial_sync_from and not settings.last_central_sync:
				start = getdate(settings.initial_sync_from)
		run.line(f"{settings.central_provider}: reading punches {start} to {end}")

		punches = []
		for window_start, window_end in date_windows(start, end, provider.max_window_days):
			batch = list(provider.fetch_punches(window_start, window_end))
			run.line(f"  {window_start} to {window_end}: {len(batch)} punches")
			punches.extend(batch)

		stored = ingest(punches, run)
		run.count(fetched=stored["fetched"], duplicates=stored["duplicates"])
		run.line(
			f"{stored['created']} new punches staged, {stored['duplicates']} already known"
			+ (f", {stored['requeued']} without a check-in queued again" if stored["requeued"] else "")
		)
		frappe.db.set_single_value(
			"Biometric Integration Settings",
			{"last_central_sync": started, "last_central_status": f"OK - {stored['created']} new punches"},
		)
		frappe.db.commit()

	if run.status == "Failed":
		frappe.db.set_single_value(
			"Biometric Integration Settings",
			"last_central_status",
			f"Failed - {(run.errors or ['?'])[-1][:120]}",
		)
		frappe.db.commit()
	return run


# ---------------------------------------------------------------------------
# devices
# ---------------------------------------------------------------------------
def device_due(device) -> bool:
	if not device.enabled:
		return False
	if not device.last_read:
		return True
	minutes = cint(device.pull_frequency) or 15
	return get_datetime(device.last_read) <= add_to_date(now_datetime(), minutes=-minutes)


def pull_device(device_name, full=False):
	device = frappe.get_doc(DEVICE, device_name)
	started = now_datetime()
	with SyncRun("Punch Pull", source=SOURCE_DEVICE, device=device.name, swallow=True) as run:
		since = None
		if not full and device.last_punch_time:
			since = get_datetime(device.last_punch_time) - DEVICE_REREAD_MARGIN
		elif not full and device.import_from:
			since = get_datetime(device.import_from)
		run.line(
			f"Connecting to {device.ip_address}:{device.port or 4370}"
			+ (f", punches since {since}" if since else "")
		)
		try:
			raw = read_punches(device, since=since)
		except DeviceUnreachable as unreachable:
			frappe.db.set_value(
				DEVICE,
				device.name,
				{"status": "Offline", "last_read": started, "last_error": str(unreachable)[:500]},
				update_modified=False,
			)
			frappe.db.commit()
			raise

		system_tz = frappe.utils.get_system_timezone()
		punches = [
			NormalizedPunch(
				source=SOURCE_DEVICE,
				identifier=p.user_id,
				id_type=ID_DEVICE,
				punch_time=to_local_naive(p.at, system_tz, device.timezone or None),
				punch_type=_zk_type(p.state),
				device=device.name,
				raw={"user_id": p.user_id, "timestamp": str(p.at), "state": p.state},
			)
			for p in raw
			if p.user_id
		]
		stored = ingest(punches, run)
		run.count(fetched=stored["fetched"], duplicates=stored["duplicates"])
		run.line(
			f"{len(raw)} punches read, {stored['created']} new, {stored['duplicates']} already known"
			+ (f", {stored['requeued']} without a check-in queued again" if stored["requeued"] else "")
		)
		latest = max((p.punch_time for p in punches), default=None)
		values = {"status": "Online", "last_read": started, "last_success": started, "last_error": None}
		if latest and (not device.last_punch_time or latest > get_datetime(device.last_punch_time)):
			values["last_punch_time"] = latest
		frappe.db.set_value(DEVICE, device.name, values, update_modified=False)
		frappe.db.commit()
	return run


def _zk_type(state):
	from .punch_rules import zk_state_to_type

	return zk_state_to_type(state)


# ---------------------------------------------------------------------------
# the whole run
# ---------------------------------------------------------------------------
def collect_all(force=False):
	"""Pull every due source, then process the queue and advance shift types."""
	if not acquire_lock():
		return {"skipped": f"A collection is already running (since {lock_holder()})."}
	try:
		settings = get_settings()
		summary = {"central": None, "devices": {}, "checkins": None}

		if (force and central_enabled(settings)) or central_due(settings):
			summary["central"] = pull_central(settings).status

		if devices_enabled(settings):
			for device in frappe.get_all(
				DEVICE, filters={"enabled": 1}, fields=["name", "enabled", "last_read", "pull_frequency"]
			):
				if force or device_due(device):
					summary["devices"][device.name] = pull_device(device.name).status

		with SyncRun("Punch Processing", source="System", swallow=True) as run:
			summary["checkins"] = process_pending(run=run)
			advance_shift_types(get_settings(), run)
		return summary
	finally:
		release_lock()
		notify()


def advance_shift_types(settings, run=None):
	"""Move each mapped Shift Type's Last Sync of Checkin forward.

	HRMS marks attendance only up to that moment, so it must never run ahead of
	the punches: a shift moves to the oldest last-success time of its sources.
	"""
	by_shift = {}
	for row in settings.get("shift_mappings") or []:
		by_shift.setdefault(row.shift_type, []).append(row)

	for shift, rows in by_shift.items():
		moments = []
		for row in rows:
			if row.source == "Central API":
				last_ok = (
					settings.last_central_sync
					if (settings.last_central_status or "").startswith("OK")
					else None
				)
			else:
				last_ok = frappe.db.get_value(DEVICE, row.device, "last_success") if row.device else None
			moments.append(get_datetime(last_ok) if last_ok else None)
		if not moments or None in moments:
			continue
		complete_to = min(moments)
		current = frappe.db.get_value("Shift Type", shift, "last_sync_of_checkin")
		if not current or complete_to > get_datetime(current):
			frappe.db.set_value("Shift Type", shift, "last_sync_of_checkin", complete_to)
			if run:
				run.line(f"Shift Type {shift}: last sync of checkin moved to {complete_to}")
	frappe.db.commit()
