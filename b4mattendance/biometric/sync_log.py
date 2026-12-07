"""Biometric Sync Log: one record per run, with counts, details and errors."""

from datetime import datetime

import frappe
from frappe.utils import now_datetime

LOG = "Biometric Sync Log"


class SyncRun:
	"""Context manager that opens a log, collects counts and lines, and closes it.

	    with SyncRun("Punch Pull", source="Device", device="front-door") as run:
	        run.count(fetched=10, created=8)
	        run.line("...")

	An exception inside the block marks the log Failed and is swallowed only if
	`swallow=True`, so a scheduler loop over many devices keeps going.
	"""

	def __init__(
		self,
		sync_type,
		source="System",
		device=None,
		reference_doctype=None,
		reference_name=None,
		swallow=False,
	):
		self.swallow = swallow
		self.counts = {"fetched": 0, "created": 0, "duplicates": 0, "skipped": 0, "failed": 0}
		self.lines = []
		self.errors = []
		self.status = None
		self.doc = frappe.get_doc(
			{
				"doctype": LOG,
				"sync_type": sync_type,
				"source": source,
				"device": device,
				"reference_doctype": reference_doctype,
				"reference_name": reference_name,
				"status": "Running",
				"started_on": now_datetime(),
				"triggered_by": frappe.session.user,
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()  # visible on the dashboard while the run is going

	@property
	def name(self):
		return self.doc.name

	def count(self, **increments):
		for key, value in increments.items():
			self.counts[key] = self.counts.get(key, 0) + (value or 0)

	def line(self, text):
		self.lines.append(f"{datetime.now():%H:%M:%S} {text}")

	def error(self, text):
		self.errors.append(str(text))
		self.line(f"ERROR: {text}")

	def __enter__(self):
		return self

	def __exit__(self, exc_type, exc, tb):
		if exc is not None:
			frappe.db.rollback()
			self.error(f"{exc_type.__name__}: {exc}")
			self.status = "Failed"
		elif not self.status:
			if self.errors or self.counts["failed"]:
				self.status = "Partial" if (self.counts["created"] or self.counts["fetched"]) else "Failed"
			else:
				self.status = "Success"
		finished = now_datetime()
		self.doc.reload()
		self.doc.update(
			{
				**self.counts,
				"status": self.status,
				"finished_on": finished,
				"duration": round((finished - self.doc.started_on).total_seconds(), 1),
				"details": "\n".join(self.lines)[-100000:],
				"error": "\n".join(self.errors)[-20000:] or None,
			}
		)
		self.doc.save(ignore_permissions=True)
		frappe.db.commit()
		return self.swallow
