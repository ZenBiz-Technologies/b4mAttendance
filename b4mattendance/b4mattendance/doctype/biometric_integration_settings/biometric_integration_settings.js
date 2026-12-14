// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.ui.form.on("Biometric Integration Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Dashboard"), () => frappe.set_route("biometric-dashboard"));

		if (frm.doc.enabled) {
			frm.add_custom_button(__("Sync Now"), () => call(frm, "sync_now"), __("Actions"));
			frm.add_custom_button(__("Process Queue"), () => call(frm, "process_queue"), __("Actions"));
		}
		frm.add_custom_button(__("Reprocess Attendance"), () => reprocess_attendance(), __("Actions"));
		if (frm.doc.collection_mode !== "Direct Devices") {
			frm.add_custom_button(__("Test Central Connection"), () => {
				frappe.call({
					method: "b4mattendance.api.test_central_connection",
					freeze: true,
					freeze_message: __("Contacting the central application..."),
				}).then(({ message }) => {
					frappe.msgprint({
						title: message.ok ? __("Connected") : __("Connection failed"),
						indicator: message.ok ? "green" : "red",
						message: frappe.utils.escape_html(message.message),
					});
				});
			}, __("Actions"));
			frm.add_custom_button(__("Back-fill Central Punches"), () => backfill(), __("Actions"));
			if (frm.doc.push_employees_to_central) {
				frm.add_custom_button(__("Push All Employees to Central"), () => {
					frappe.confirm(__("Create or update every active Employee in the central application?"), () =>
						call(frm, "push_all_employees_to_central"));
				}, __("Actions"));
			}
		}
		render_webhook_help(frm);
	},
	enable_webhook: render_webhook_help,
});

function call(frm, method, args) {
	return frappe.call({ method: `b4mattendance.api.${method}`, args, freeze: true }).then(({ message }) => {
		if (typeof message === "string") {
			frappe.show_alert({ message, indicator: "green" });
		} else if (message) {
			frappe.msgprint({
				title: __("Done"),
				message: Object.entries(message).map(([k, v]) => `${frappe.utils.escape_html(k)}: <b>${v}</b>`).join("<br>"),
			});
		}
		frm.reload_doc();
	});
}

function backfill() {
	const d = new frappe.ui.Dialog({
		title: __("Back-fill Central Punches"),
		fields: [
			{ fieldname: "from_date", fieldtype: "Date", label: __("From Date"), reqd: 1, default: frappe.datetime.add_days(frappe.datetime.get_today(), -7) },
			{ fieldname: "to_date", fieldtype: "Date", label: __("To Date"), reqd: 1, default: frappe.datetime.get_today() },
		],
		primary_action_label: __("Queue"),
		primary_action(values) {
			frappe.call({ method: "b4mattendance.api.pull_central_range", args: values }).then(({ message }) => {
				d.hide();
				frappe.show_alert({ message, indicator: "green" });
			});
		},
	});
	d.show();
}

function reprocess_attendance(employee) {
	const d = new frappe.ui.Dialog({
		title: __("Reprocess Attendance"),
		fields: [
			{ fieldname: "from_date", fieldtype: "Date", label: __("From Date"), reqd: 1, default: frappe.datetime.add_days(frappe.datetime.get_today(), -7) },
			{ fieldname: "to_date", fieldtype: "Date", label: __("To Date"), reqd: 1, default: frappe.datetime.add_days(frappe.datetime.get_today(), -1) },
			{ fieldname: "employee", fieldtype: "Link", options: "Employee", label: __("Employee"), default: employee, description: __("Leave empty for all employees with check-ins in the period.") },
			{ fieldtype: "HTML", options: `<p class="text-muted small">${__("Attendance made from check-ins, and Absent on days that have check-ins, is cancelled and marked again from the check-ins. Attendance from a Leave Application or an Attendance Request is kept.")}</p>` },
		],
		primary_action_label: __("Reprocess"),
		primary_action(values) {
			frappe.call({ method: "b4mattendance.api.reprocess_attendance", args: values }).then(({ message }) => {
				d.hide();
				frappe.show_alert({ message, indicator: "green" });
			});
		},
	});
	d.show();
}

function render_webhook_help(frm) {
	const field = frm.get_field("webhook_help");
	if (!field) return;
	const url = `${window.location.origin}/api/method/b4mattendance.api.receive_punches`;
	field.$wrapper.html(`
		<div class="text-muted small">
			<p><b>${__("Endpoint")}</b><br><code>POST ${url}</code></p>
			<p><b>${__("Header")}</b><br><code>X-Biometric-Token: &lt;${__("Webhook Token")}&gt;</code>
			<a class="reveal-token" href="#">${__("show token")}</a></p>
			<p><b>${__("Body")}</b><br><code>{"punches": [{"employee_id": "1001", "device_id": "BRANCH01-BIO01",
			"punch_datetime": "2026-12-02 09:05:12", "punch_type": "IN"}]}</code></p>
		</div>`);
	field.$wrapper.find(".reveal-token").on("click", (e) => {
		e.preventDefault();
		frappe.call("b4mattendance.b4mattendance.doctype.biometric_integration_settings.biometric_integration_settings.reveal_webhook_token")
			.then(({ message }) => frappe.msgprint({ title: __("Webhook Token"), message: `<code>${frappe.utils.escape_html(message || __("Not set - save the form first"))}</code>` }));
	});
}
