// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.ui.form.on("Biometric Device", {
	refresh(frm) {
		const color = { Online: "green", Offline: "red" }[frm.doc.status] || "gray";
		frm.page.set_indicator(__(frm.doc.status || "Unknown"), color);
		if (frm.is_new()) return;

		const api = (method, args, opts = {}) =>
			frappe.call({ method: `b4mattendance.api.${method}`, args: { device: frm.doc.name, ...args }, freeze: true, ...opts });

		frm.add_custom_button(__("Test Connection"), () =>
			api("test_device", {}, { freeze_message: __("Connecting to {0}...", [frm.doc.ip_address]) }).then(({ message }) => {
				frappe.msgprint({
					title: message.ok ? __("Device answered") : __("Device unreachable"),
					indicator: message.ok ? "green" : "red",
					message: frappe.utils.escape_html(message.message),
				});
				frm.reload_doc();
			}));

		frm.add_custom_button(__("Read Punches Now"), () =>
			api("pull_device_now").then(({ message }) => frappe.show_alert({ message, indicator: "green" })), __("Actions"));

		frm.add_custom_button(__("Re-read Whole Device"), () =>
			frappe.confirm(__("Read every punch on the device again? Already-known punches are skipped."), () =>
				api("pull_device_now", { full: 1 }).then(({ message }) => frappe.show_alert({ message, indicator: "green" }))), __("Actions"));

		frm.add_custom_button(__("Device Users"), () => show_users(frm, api), __("Actions"));

		if (frm.doc.sync_employees) {
			frm.add_custom_button(__("Push Employees to Device"), () =>
				api("push_employees_to_device").then(({ message }) => frappe.show_alert({ message, indicator: "green" })), __("Actions"));
		}

		frm.add_custom_button(__("Clear Device Memory"), () => clear_memory(frm), __("Actions"));
		frm.add_custom_button(__("Punches"), () => frappe.set_route("List", "Biometric Punch", { device: frm.doc.name }), __("View"));
		frm.add_custom_button(__("Sync Logs"), () => frappe.set_route("List", "Biometric Sync Log", { device: frm.doc.name }), __("View"));
	},
});

function show_users(frm, api) {
	api("device_users", {}, { freeze_message: __("Reading users...") }).then(({ message: users }) => {
		const rows = (users || []).map((u) => `<tr>
			<td>${u.uid}</td><td>${frappe.utils.escape_html(u.user_id)}</td><td>${frappe.utils.escape_html(u.name || "")}</td>
			<td>${u.employee ? `<a href="/desk/employee/${encodeURIComponent(u.employee)}">${frappe.utils.escape_html(u.employee)}</a>` : `<span class="text-danger">${__("Not mapped")}</span>`}</td>
		</tr>`).join("");
		frappe.msgprint({
			title: __("{0} users on {1}", [(users || []).length, frm.doc.name]),
			wide: true,
			message: `<table class="table table-bordered table-sm"><thead><tr>
				<th>UID</th><th>${__("User ID")}</th><th>${__("Name")}</th><th>${__("Employee")}</th></tr></thead>
				<tbody>${rows}</tbody></table>`,
		});
	});
}

function clear_memory(frm) {
	const d = new frappe.ui.Dialog({
		title: __("Clear Device Memory"),
		fields: [
			{ fieldtype: "HTML", options: `<p class="text-danger">${__("All punches are read and staged first, then the device's attendance memory is erased. This cannot be undone.")}</p>` },
			{ fieldname: "confirm_name", fieldtype: "Data", label: __("Type the device name ({0}) to confirm", [frm.doc.name]), reqd: 1 },
		],
		primary_action_label: __("Erase"),
		primary_action({ confirm_name }) {
			frappe.call({
				method: "b4mattendance.api.clear_device_memory",
				args: { device: frm.doc.name, confirm_name },
				freeze: true,
				freeze_message: __("Reading and erasing..."),
			}).then(({ message }) => {
				d.hide();
				frappe.show_alert({ message, indicator: "orange" });
				frm.reload_doc();
			});
		},
	});
	d.get_primary_btn().addClass("btn-danger");
	d.show();
}
