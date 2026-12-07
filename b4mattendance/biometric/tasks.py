"""Scheduler entry points (wired in hooks.scheduler_events)."""

import frappe
from frappe.utils import add_days, cint, now_datetime

from .settings import get_settings

COLLECT_JOB = "b4mattendance.biometric.collector.collect_all"


def enqueue_collection(force=False):
	"""Put one collection on the long queue; a second request while one is
	queued or running is a no-op (job_id dedupe + the run lock)."""
	frappe.enqueue(
		COLLECT_JOB,
		force=force,
		queue="long",
		timeout=1500,
		job_id="b4m_biometric_collect_all",
		deduplicate=True,
	)


def run_due_syncs():
	"""Every 5 minutes: the collector itself decides which sources are due."""
	settings = get_settings()
	if settings.enabled:
		enqueue_collection()


def retry_failed():
	"""Hourly: try Unmapped/Failed punches again (a mapping may have been fixed)."""
	settings = get_settings()
	if not settings.enabled:
		return
	from .processor import process_pending
	from .sync_log import SyncRun

	pending = frappe.db.count("Biometric Punch", {"status": ["in", ["Pending", "Unmapped", "Failed"]]})
	if not pending:
		return
	with SyncRun("Punch Processing", source="System", swallow=True) as run:
		run.line(f"Hourly retry of {pending} queued punches")
		process_pending(run=run)


def purge_old_records():
	"""Daily: keep the log and staging tables a sensible size."""
	settings = get_settings()
	log_days = cint(settings.log_retention_days) or 90
	punch_days = cint(settings.punch_retention_days) or 180
	frappe.db.delete("Biometric Sync Log", {"creation": ["<", add_days(now_datetime(), -log_days)]})
	frappe.db.delete(
		"Biometric Punch",
		{
			"status": ["in", ["Processed", "Duplicate", "Ignored"]],
			"creation": ["<", add_days(now_datetime(), -punch_days)],
		},
	)
	frappe.db.commit()
