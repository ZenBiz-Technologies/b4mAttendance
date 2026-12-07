"""Generate the Frappe 16.5x desk files (desktop tile, Dock, Sidebars) for b4mattendance.

Edit SPEC, run `python3 scripts/gen_desk.py` from the repo root, then
`bench --site <site> migrate`. SPEC is the source of truth: keep it in git.
"""

import datetime
import json
import os
import re

# ───────────────────────────── SPEC ─────────────────────────────
SPEC = {
	"app": "b4mattendance",
	"app_title": "B4M Attendance",  # must match hooks.app_title
	"logo": "/assets/b4mattendance/images/logo.svg",
	"tiles": [{"label": "B4M Attendance", "link": "auto"}],
	"rail": [
		{
			"title": "Biometric Hub",
			"module": "B4Mattendance",
			"icon": "scan-face",
			"items": [
				("workspace", "Home", "Biometric Hub", "home"),
				("page", "Dashboard", "biometric-dashboard", "layout-dashboard"),
				("doctype", "Employee Checkin", "Employee Checkin", "clock"),
				("doctype", "Attendance", "Attendance", "calendar-days"),
				("doctype", "Biometric Punches", "Biometric Punch", "list-checks"),
				("doctype", "Sync Logs", "Biometric Sync Log", "file-text"),
				(
					"section",
					"Reports",
					"chart-column",
					[
						("report", "Daily Punches", "Biometric Daily Punches"),
						("report", "Unmapped Users", "Unmapped Biometric Users"),
						("report", "Monthly Attendance Sheet", "Monthly Attendance Sheet"),
					],
				),
			],
		},
		{
			"title": "Biometric Devices",
			"module": "B4Mattendance",
			"icon": "monitor-smartphone",
			"items": [
				("doctype", "Devices", "Biometric Device", "router"),
				("doctype", "Punches", "Biometric Punch", "list-checks"),
				("doctype", "Sync Logs", "Biometric Sync Log", "file-text"),
				("doctype", "Employees", "Employee", "users"),
				("page", "Dashboard", "biometric-dashboard", "layout-dashboard"),
			],
		},
		{
			"title": "Central Attendance",
			"module": "B4Mattendance",
			"icon": "cloud",
			"items": [
				("doctype", "Integration Settings", "Biometric Integration Settings", "settings"),
				("doctype", "Employees", "Employee", "users"),
				("doctype", "Punches", "Biometric Punch", "cloud-download"),
				("doctype", "Sync Logs", "Biometric Sync Log", "file-text"),
				("report", "Unmapped Users", "Unmapped Biometric Users", "users"),
			],
		},
		{
			"title": "Biometric Setup",
			"module": "B4Mattendance",
			"icon": "settings",
			"items": [
				("doctype", "Integration Settings", "Biometric Integration Settings", "settings"),
				("doctype", "Devices", "Biometric Device", "router"),
				(
					"section",
					"Shifts & Attendance",
					"calendar-days",
					[
						("doctype", "Shift Type", "Shift Type"),
						("doctype", "Shift Assignment", "Shift Assignment"),
						("doctype", "Holiday List", "Holiday List"),
					],
				),
				(
					"section",
					"Organisation",
					"users",
					[
						("doctype", "Employee", "Employee"),
						("doctype", "Branch", "Branch"),
						("doctype", "Department", "Department"),
					],
				),
			],
		},
	],
}
# ────────────────────────────────────────────────────────────────

NOW = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), SPEC["app"])


def scrub(s):
	return s.replace(" ", "_").replace("-", "_").lower()


def slug(s):
	return re.sub(r"\s+", "-", s.lower().replace("&", " and ").strip())


FLAGS = {
	"added": 0,
	"child": 0,
	"collapsible": 1,
	"hidden": 0,
	"indent": 0,
	"is_default_module": 0,
	"keep_closed": 0,
	"open_in_new_tab": 0,
	"show_arrow": 0,
}
TYPES = {
	"doctype": "DocType",
	"report": "Report",
	"workspace": "Workspace",
	"page": "Page",
	"dashboard": "Dashboard",
}


def meta(doctype, name):
	return {
		"app": SPEC["app"],
		"creation": NOW,
		"modified": NOW,
		"docstatus": 0,
		"idx": 0,
		"doctype": doctype,
		"name": name,
		"owner": "Administrator",
		"modified_by": "Administrator",
		"standard": 1,
	}


def dump(path, doc):
	os.makedirs(os.path.dirname(path), exist_ok=True)
	with open(path, "w") as f:
		f.write(json.dumps(doc, indent=1, sort_keys=True) + "\n")
	print("wrote", os.path.relpath(path))


def link(kind, label, target, icon=None, child=0):
	row = {**FLAGS, "type": "Link", "label": label, "child": child}
	if kind == "url":
		row.update(link_type="URL", url=target)
	else:
		row.update(link_type=TYPES[kind], link_to=target)
	if icon:
		row["icon"] = icon
	return row


def rows(items):
	out = []
	for it in items:
		if it[0] == "section":
			_, label, icon, children = it
			out.append(
				{
					**FLAGS,
					"type": "Section Break",
					"label": label,
					"icon": icon,
					"link_type": "DocType",
					"indent": 1,
					"keep_closed": 1,
				}
			)
			out += [link(*c, child=1) for c in children]
		else:
			out.append(link(*it))
	return [
		{"doctype": "Sidebar Item", "parentfield": "items", "parenttype": "Sidebar", "idx": i, **r}
		for i, r in enumerate(out, 1)
	]


bad = [r["title"] for r in SPEC["rail"] if re.search(r"[/?#%\\]", r["title"])]
assert not bad, f"unroutable characters in titles: {bad}"
assert len({slug(r["title"]) for r in SPEC["rail"]}) == len(SPEC["rail"]), "duplicate slugs"

for r in SPEC["rail"]:
	doc = meta("Sidebar", r["title"])
	doc.update(title=r["title"], module=r["module"], header_icon=r["icon"], items=rows(r["items"]))
	s = scrub(r["title"])
	dump(f"{ROOT}/{scrub(r['module'])}/sidebar/{s}/{s}.json", doc)

dock = meta("Dock", SPEC["app"])
dock.update(
	user="",
	items=[
		{
			"added": 0,
			"hidden": 0,
			"icon": r["icon"],
			"link_type": "Sidebar",
			"link_to": r["title"],
			"title": r["title"],
		}
		for r in SPEC["rail"]
	],
)
dump(f"{ROOT}/dock/{SPEC['app']}/{SPEC['app']}.json", dock)

first_url = "/desk/" + slug(SPEC["rail"][0]["title"])
for n, t in enumerate(SPEC["tiles"]):
	tile = meta("Desktop Icon", t["label"])
	tile.update(
		label=t["label"],
		icon_type="App",
		link_type="External",
		hidden=0,
		idx=20 + n,
		link=first_url if t["link"] == "auto" else t["link"],
		logo_url=t.get("logo", SPEC["logo"]),
		roles=[],
	)
	dump(f"{ROOT}/desktop_icon/{scrub(t['label'])}.json", tile)

print(f"\nSet hooks.add_to_apps_screen route to: {first_url}")
