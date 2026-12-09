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
	"app_title": "Attendance",  # must match hooks.app_title
	"logo": "/assets/b4mattendance/images/logo.svg",
	"tiles": [{"label": "Attendance", "link": "auto"}],
	"rail": [
		{
			"title": "Biometric Attendance",
			"rail_label": "Attendance",  # shown on the icon rail; the title stays the URL
			"module": "B4Mattendance",
			"icon": "scan-face",
			"items": [
				("workspace", "Home", "Biometric Attendance", "home"),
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

# The home workspace (opened by the tile and the first rail icon). Everything the app
# offers is pinned here: shortcuts across the top, then link cards.
# A workspace's URL is /desk/<slug(name)> and the desk resolves workspaces before
# doctypes, so it must not be named after a DocType ("Attendance" would hide the
# HRMS Attendance list).
WORKSPACE = {
	"name": "Biometric Attendance",  # the URL: /desk/biometric-attendance
	"title": "Attendance",  # what the page shows
	"module": "B4Mattendance",
	"icon": "scan-face",
	"heading": "Attendance",
	"subheading": "Biometric devices and SalaryBox, into Employee Checkin and Attendance",
	"roles": ["System Manager", "HR Manager", "HR User"],
	# (label, kind, target, color, extra)  kind: doctype | report | page | url
	"shortcuts": [
		("Dashboard", "page", "biometric-dashboard", "Blue", {}),
		(
			"Pending punches",
			"doctype",
			"Biometric Punch",
			"Orange",
			{"status": "Pending", "format": "{} pending"},
		),
		(
			"Unmapped punches",
			"doctype",
			"Biometric Punch",
			"Yellow",
			{"status": "Unmapped", "format": "{} unmapped"},
		),
		("Failed punches", "doctype", "Biometric Punch", "Red", {"status": "Failed", "format": "{} failed"}),
		(
			"Devices",
			"doctype",
			"Biometric Device",
			"Green",
			{"filters": [["status", "=", "Offline"], ["enabled", "=", 1]], "format": "{} offline"},
		),
		("Biometric Punches", "doctype", "Biometric Punch", "Grey", {}),
		("Sync Logs", "doctype", "Biometric Sync Log", "Grey", {}),
		("Employee Checkin", "doctype", "Employee Checkin", "Cyan", {}),
		("Attendance", "doctype", "Attendance", "Cyan", {}),
		("Employees", "doctype", "Employee", "Purple", {}),
		("Shift Type", "doctype", "Shift Type", "Purple", {}),
		("Daily Punches", "report", "Biometric Daily Punches", "Pink", {}),
		("Unmapped Users", "report", "Unmapped Biometric Users", "Pink", {}),
		("Monthly Attendance Sheet", "report", "Monthly Attendance Sheet", "Pink", {}),
		("Settings", "doctype", "Biometric Integration Settings", "Grey", {}),
	],
	# card label -> [(kind, target)]
	"cards": [
		(
			"Biometric Collection",
			[
				("doctype", "Biometric Device"),
				("doctype", "Biometric Punch"),
				("doctype", "Biometric Sync Log"),
				("page", "biometric-dashboard"),
			],
		),
		(
			"Check-ins & Attendance",
			[
				("doctype", "Employee Checkin"),
				("doctype", "Attendance"),
				("doctype", "Attendance Request"),
				("doctype", "Employee Attendance Tool"),
			],
		),
		(
			"Reports",
			[
				("report", "Biometric Daily Punches"),
				("report", "Unmapped Biometric Users"),
				("report", "Monthly Attendance Sheet"),
				("report", "Shift Attendance"),
				("report", "Employee Hours Utilization Based On Timesheet"),
			],
		),
		(
			"Shifts",
			[
				("doctype", "Shift Type"),
				("doctype", "Shift Assignment"),
				("doctype", "Shift Request"),
				("doctype", "Holiday List"),
			],
		),
		(
			"Employees",
			[
				("doctype", "Employee"),
				("doctype", "Branch"),
				("doctype", "Department"),
				("doctype", "Designation"),
			],
		),
		(
			"Setup",
			[
				("doctype", "Biometric Integration Settings"),
				("doctype", "Biometric Device"),
				("doctype", "HR Settings"),
			],
		),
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
			"title": r.get("rail_label", r["title"]),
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


# ── workspace ──
KIND = {"doctype": "DocType", "report": "Report", "page": "Page", "url": "URL"}
ws = meta("Workspace", WORKSPACE["name"])
shortcuts, links, content = [], [], []
content.append(
	{
		"id": "b4mhead001",
		"type": "header",
		"data": {
			"text": f'<span class="h4"><b>{WORKSPACE["heading"]}</b></span> '
			f'<span class="text-muted">{WORKSPACE["subheading"]}</span>',
			"col": 12,
		},
	}
)
for n, (label, kind, target, color, extra) in enumerate(WORKSPACE["shortcuts"]):
	sc = {"label": label, "type": KIND[kind], "color": color}
	if kind == "url":
		sc["url"] = target
	else:
		sc["link_to"] = target
	if kind == "doctype":
		sc["doc_view"] = "" if target.endswith("Settings") else "List"
		filters = extra.get("filters") or ([["status", "=", extra["status"]]] if "status" in extra else [])
		if filters:
			sc["stats_filter"] = json.dumps([[target, f, op, v, False] for f, op, v in filters])
			sc["format"] = extra["format"]
	shortcuts.append(sc)
	content.append({"id": f"b4msc{n:05d}", "type": "shortcut", "data": {"shortcut_name": label, "col": 3}})
content.append({"id": "b4mspace01", "type": "spacer", "data": {"col": 12}})
for n, (card, items) in enumerate(WORKSPACE["cards"]):
	links.append(
		{
			"type": "Card Break",
			"label": card,
			"link_count": len(items),
			"hidden": 0,
			"is_query_report": 0,
			"onboard": 0,
		}
	)
	for kind, target in items:
		label = "Biometric Dashboard" if target == "biometric-dashboard" else target
		links.append(
			{
				"type": "Link",
				"label": label,
				"link_type": KIND[kind],
				"link_to": target,
				"link_count": 0,
				"hidden": 0,
				"onboard": 0,
				"is_query_report": 1 if kind == "report" else 0,
			}
		)
	content.append({"id": f"b4mcard{n:03d}", "type": "card", "data": {"card_name": card, "col": 4}})
ws.update(
	label=WORKSPACE["name"],
	title=WORKSPACE["title"],
	module=WORKSPACE["module"],
	icon=WORKSPACE["icon"],
	indicator_color="blue",
	public=1,
	is_hidden=0,
	hide_custom=0,
	for_user="",
	parent_page="",
	sequence_id=30.0,
	content=json.dumps(content),
	shortcuts=[
		{
			"doctype": "Workspace Shortcut",
			"parentfield": "shortcuts",
			"parenttype": "Workspace",
			"idx": i,
			**r,
		}
		for i, r in enumerate(shortcuts, 1)
	],
	links=[
		{"doctype": "Workspace Link", "parentfield": "links", "parenttype": "Workspace", "idx": i, **r}
		for i, r in enumerate(links, 1)
	],
	charts=[],
	number_cards=[],
	quick_lists=[],
	custom_blocks=[],
	roles=[{"doctype": "Has Role", "role": r} for r in WORKSPACE["roles"]],
)
ws.pop("standard")
w = scrub(WORKSPACE["name"])
dump(f"{ROOT}/{scrub(WORKSPACE['module'])}/workspace/{w}/{w}.json", ws)

print(f"\nSet hooks.add_to_apps_screen route to: {first_url}")
