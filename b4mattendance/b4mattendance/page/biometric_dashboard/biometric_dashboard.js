// B4M Attendance: live biometric integration dashboard.

frappe.pages["biometric-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Biometric Dashboard"), single_column: true });
	wrapper.dashboard = new B4MDashboard(page);
};

frappe.pages["biometric-dashboard"].refresh = function (wrapper) {
	wrapper.dashboard && wrapper.dashboard.load();
};

const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const ago = (v) => (v ? comment_when(v) : `<span class="text-muted">${__("never")}</span>`);
const STATUS_COLORS = { Online: "green", Offline: "red", Unknown: "gray", Success: "green", Partial: "orange",
	Failed: "red", Running: "blue", Skipped: "gray" };
const pill = (s) => `<span class="indicator-pill ${STATUS_COLORS[s] || "gray"}">${esc(__(s || "Unknown"))}</span>`;

class B4MDashboard {
	constructor(page) {
		this.page = page;
		this.days = 14;
		this.$body = $(`<div class="b4m-dash"></div>`).appendTo(page.main);
		this.setup_actions();
		frappe.realtime.on("b4m_biometric_update", frappe.utils.debounce(() => this.load(), 1500));
		this.load();
		this.timer = setInterval(() => document.visibilityState === "visible" && this.load(), 60000);
	}

	setup_actions() {
		this.page.set_primary_action(__("Sync Now"), () => this.call("sync_now"), "refresh-cw");
		this.page.add_inner_button(__("Process Queue"), () => this.call("process_queue"));
		this.page.add_menu_item(__("Settings"), () => frappe.set_route("Form", "Biometric Integration Settings"));
		this.page.add_menu_item(__("Devices"), () => frappe.set_route("List", "Biometric Device"));
		this.page.add_menu_item(__("Push All Employees to Central"), () =>
			frappe.confirm(__("Create or update every active Employee in the central application?"), () =>
				this.call("push_all_employees_to_central")));
		this.days_field = this.page.add_field({
			fieldname: "days", label: __("Days"), fieldtype: "Select", options: ["7", "14", "30", "60", "90"], default: "14",
			change: () => { this.days = this.days_field.get_value(); this.load(); },
		});
	}

	call(method) {
		return frappe.call({ method: `b4mattendance.api.${method}`, freeze: true }).then(({ message }) => {
			const text = typeof message === "string" ? message
				: Object.entries(message || {}).map(([k, v]) => `${k}: ${v}`).join(", ");
			frappe.show_alert({ message: esc(text), indicator: "green" }, 7);
			this.load();
		});
	}

	load() {
		return frappe.call("b4mattendance.api.dashboard_data", { days: this.days }).then(({ message }) => {
			this.data = message;
			this.render();
		});
	}

	render() {
		const d = this.data, k = d.kpi, s = d.settings;
		if (!d.can_manage) this.page.clear_primary_action();
		this.$body.html(`
			${this.banner(s, d.running)}
			<div class="b4m-kpis">
				${this.kpi(__("Check-ins today"), k.checkins_today, __("{0} of {1} employees", [k.present_today, k.active_employees]), "", ["List", "Employee Checkin", { time: [">=", frappe.datetime.get_today()] }])}
				${this.kpi(__("Active employees"), k.active_employees, __("{0} linked to biometric · {1} not", [k.linked, k.not_linked]), "", ["List", "Employee", { status: "Active" }])}
				${this.kpi(__("Not punched today"), k.not_punched_today, __("active employees"), k.not_punched_today ? "warn" : "good", null)}
				${this.kpi(__("Inactive employees"), k.inactive_employees, __("{0} punches ignored", [k.inactive_punches]), "", ["List", "Biometric Punch", { status: "Ignored", error: ["like", "Employee % is %"] }])}
				${this.kpi(__("Pending punches"), k.pending, __("waiting to be processed"), k.pending ? "warn" : "", ["List", "Biometric Punch", { status: "Pending" }])}
				${this.kpi(__("Unmapped punches"), k.unmapped, __("no matching Employee"), k.unmapped ? "warn" : "", ["List", "Biometric Punch", { status: "Unmapped" }])}
				${this.kpi(__("Failed punches"), k.failed, __("retried hourly"), k.failed ? "bad" : "", ["List", "Biometric Punch", { status: "Failed" }])}
				${this.kpi(__("Devices online"), `${k.devices_online}/${k.devices_total}`, k.devices_offline ? __("{0} offline", [k.devices_offline]) : __("all reachable"), k.devices_offline ? "bad" : (k.devices_total ? "good" : ""), ["List", "Biometric Device"])}
				${this.kpi(__("Missing device ID"), k.no_device_id, __("active employees"), k.no_device_id ? "warn" : "", ["List", "Employee", { status: "Active", attendance_device_id: ["is", "not set"] }])}
				${s.mode !== "Direct Devices" ? this.kpi(__("Missing central ID"), k.no_central_id, __("active employees"), k.no_central_id ? "warn" : "", ["List", "Employee", { status: "Active", b4m_salarybox_id: ["is", "not set"] }]) : ""}
			</div>
			<div class="b4m-grid">
				<div class="b4m-card"><h6>${__("Check-ins per day")}<span class="text-muted small">${__("last {0} days", [this.days])}</span></h6>
					<div class="body"><div class="b4m-chart"></div></div></div>
				<div class="b4m-card"><h6>${__("Punches by source")}</h6><div class="body">${this.sources(d.by_source)}</div></div>
			</div>
			<div class="b4m-grid">
				<div class="b4m-card"><h6>${__("Punched vs not punched")}<span class="text-muted small">${__("active employees, last {0} days", [this.days])}</span></h6>
					<div class="body"><div class="b4m-chart-punched"></div></div></div>
				<div class="b4m-card b4m-not-punched"><h6>${__("Not punched today")}<span class="text-muted small">${k.not_punched_today}</span></h6>
					<div class="body">${this.not_punched(d.not_punched, k.not_punched_today)}</div></div>
			</div>
			<div class="b4m-card" style="margin-bottom:16px"><h6>${__("Devices")}<a href="/desk/biometric-device/new" class="small">${__("+ Add device")}</a></h6>
				<div class="body">${this.devices(d.devices)}</div></div>
			<div class="b4m-grid">
				<div class="b4m-card"><h6>${__("Recent sync runs")}<a href="/desk/biometric-sync-log" class="small">${__("All logs")}</a></h6>
					<div class="body">${this.logs(d.recent_logs)}</div></div>
				<div class="b4m-card"><h6>${__("Unmapped identifiers")}<a href="/desk/query-report/Unmapped Biometric Users" class="small">${__("Report")}</a></h6>
					<div class="body">${this.unmapped(d.unmapped)}</div></div>
			</div>`);
		this.$body.find(".b4m-kpi[data-route]").on("click", (e) => frappe.set_route(...JSON.parse(e.currentTarget.dataset.route)));
		this.$body.find(".b4m-kpi:not([data-route])").on("click", () =>
			this.$body.find(".b4m-not-punched")[0].scrollIntoView({ behavior: "smooth" }));
		this.chart(d.chart);
		this.punched_chart(d.chart);
	}

	not_punched(rows, total) {
		if (!rows.length) return `<div class="empty">${__("Every active employee has punched today")}</div>`;
		return `<table><tbody>${rows.map((r) => `<tr>
			<td><a href="/desk/employee/${encodeURIComponent(r.name)}">${esc(r.employee_name || r.name)}</a>
				<div class="text-muted small">${esc(r.name)}${r.department ? ` · ${esc(r.department)}` : ""}</div></td>
			<td class="num">${r.linked ? "" : `<span class="indicator-pill orange">${__("No biometric ID")}</span>`}</td>
		</tr>`).join("")}</tbody></table>
		${total > rows.length ? `<div class="text-muted small" style="padding:8px">${__("and {0} more", [total - rows.length])}</div>` : ""}`;
	}

	punched_chart(c) {
		const el = this.$body.find(".b4m-chart-punched")[0];
		if (!el) return;
		new frappe.Chart(el, {
			type: "bar",
			height: 240,
			colors: ["#29cd42", "#ff5858"],
			axisOptions: { xIsSeries: 1, shortenYAxisNumbers: 1 },
			barOptions: { stacked: 1, spaceRatio: 0.4 },
			data: {
				labels: c.labels.map((l) => frappe.datetime.str_to_user(l).slice(0, 5)),
				datasets: [
					{ name: __("Punched"), values: c.punched },
					{ name: __("Not punched"), values: c.not_punched },
				],
			},
		});
	}

	banner(s, running) {
		const central = s.mode !== "Direct Devices"
			? `<span class="pill">${esc(s.provider)}: ${s.last_central_status ? esc(s.last_central_status) : __("not synced yet")} · ${ago(s.last_central_sync)}</span>` : "";
		return `<div class="b4m-banner">
			${s.enabled ? `<span class="indicator-pill green">${__("Integration enabled")}</span>` : `<span class="indicator-pill red">${__("Integration disabled")}</span>`}
			<span class="pill">${__("Mode")}: <b>${esc(__(s.mode || ""))}</b></span>
			${central}
			<span class="pill">${__("Push to central")}: ${s.push_central ? __("on") : __("off")} · ${__("to devices")}: ${s.push_devices ? __("on") : __("off")}</span>
			${s.webhook ? `<span class="pill">${__("Webhook on")}</span>` : ""}
			${running ? `<span class="indicator-pill blue">${__("Sync running since {0}", [esc(running.slice(11, 19))])}</span>` : ""}
			${!s.enabled ? `<a href="/desk/biometric-integration-settings">${__("Open settings to enable")}</a>` : ""}
		</div>`;
	}

	kpi(label, value, hint, tone, route) {
		const attr = route ? ` data-route='${esc(JSON.stringify(route))}'` : "";
		return `<div class="b4m-kpi ${tone}"${attr}>
			<div class="label">${label}</div><div class="value">${esc(value)}</div><div class="hint">${hint}</div></div>`;
	}

	sources(rows) {
		if (!rows || !rows.length) return `<div class="empty">${__("No punches in this period")}</div>`;
		const total = rows.reduce((a, r) => a + r.total, 0);
		return `<table>${rows.map((r) => `<tr><td>${esc(__(r.source))}</td><td class="num">${format_number(r.total, null, 0)}</td>
			<td class="num text-muted">${Math.round((r.total * 100) / total)}%</td></tr>`).join("")}</table>`;
	}

	devices(rows) {
		if (!rows.length) return `<div class="empty">${__("No devices yet. Add a ZKTeco device, or use the central API.")}</div>`;
		return `<table><thead><tr><th>${__("Device")}</th><th>${__("Status")}</th><th>${__("Address")}</th><th>${__("Branch")}</th>
			<th>${__("Last read")}</th><th>${__("Last success")}</th><th>${__("Latest punch")}</th></tr></thead><tbody>
			${rows.map((r) => `<tr>
				<td><a href="/desk/biometric-device/${encodeURIComponent(r.name)}">${esc(r.name)}</a>${r.enabled ? "" : ` <span class="text-muted small">(${__("disabled")})</span>`}
					${r.last_error && r.status === "Offline" ? `<div class="err">${esc(r.last_error.slice(0, 140))}</div>` : ""}</td>
				<td>${pill(r.status)}</td><td>${esc(r.ip_address)}:${esc(r.port || 4370)}</td><td>${esc(r.branch || "")}</td>
				<td>${ago(r.last_read)}</td><td>${ago(r.last_success)}</td><td>${r.last_punch_time ? esc(frappe.datetime.str_to_user(r.last_punch_time)) : ""}</td>
			</tr>`).join("")}</tbody></table>`;
	}

	logs(rows) {
		if (!rows.length) return `<div class="empty">${__("No sync runs yet")}</div>`;
		return `<table><thead><tr><th>${__("Run")}</th><th>${__("Status")}</th><th>${__("When")}</th>
			<th class="num">${__("Fetched")}</th><th class="num">${__("Created")}</th><th class="num">${__("Dup.")}</th><th class="num">${__("Failed")}</th></tr></thead><tbody>
			${rows.map((r) => `<tr>
				<td><a href="/desk/biometric-sync-log/${encodeURIComponent(r.name)}">${esc(__(r.sync_type))}</a>
					<div class="text-muted small">${esc(r.device || __(r.source))}</div></td>
				<td>${pill(r.status)}</td><td>${ago(r.started_on)}</td>
				<td class="num">${r.fetched || 0}</td><td class="num">${r.created || 0}</td><td class="num">${r.duplicates || 0}</td><td class="num">${r.failed || 0}</td>
			</tr>`).join("")}</tbody></table>`;
	}

	unmapped(rows) {
		if (!rows.length) return `<div class="empty">${__("Every punch matched an Employee")}</div>`;
		return `<table><thead><tr><th>${__("ID")}</th><th>${__("Source")}</th><th class="num">${__("Punches")}</th></tr></thead><tbody>
			${rows.map((r) => `<tr><td><b>${esc(r.biometric_user_id)}</b><div class="text-muted small">${esc(__(r.id_type))}</div></td>
				<td>${esc(r.device || __(r.source))}</td><td class="num">${r.punches}</td></tr>`).join("")}</tbody></table>`;
	}

	chart(c) {
		const el = this.$body.find(".b4m-chart")[0];
		if (!el) return;
		new frappe.Chart(el, {
			type: "bar",
			height: 240,
			colors: ["#7cd6fd", "#5e64ff"],
			axisOptions: { xIsSeries: 1, shortenYAxisNumbers: 1 },
			barOptions: { spaceRatio: 0.4 },
			data: {
				labels: c.labels.map((l) => frappe.datetime.str_to_user(l).slice(0, 5)),
				datasets: [
					{ name: __("Check-ins"), values: c.checkins },
					{ name: __("Employees"), values: c.people },
				],
			},
		});
	}
}
