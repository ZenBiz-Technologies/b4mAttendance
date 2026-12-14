frappe.ui.form.on("Employee", {
	refresh(frm) {
		if (frm.is_new() || !frappe.user.has_role(["System Manager", "HR Manager"])) return;
		frm.add_custom_button(__("Push to Biometric"), () =>
			frappe.call({ method: "b4mattendance.api.push_employee", args: { employee: frm.doc.name }, freeze: true })
				.then(({ message }) => {
					frappe.show_alert({ message: __("Biometric push: {0}", [(message || []).flat().join(", ") || __("nothing enabled")]), indicator: "green" });
					frm.reload_doc();
				}), __("Actions"));
		frm.add_custom_button(__("Reprocess Attendance"), () => {
			const d = new frappe.ui.Dialog({
				title: __("Reprocess Attendance for {0}", [frm.doc.employee_name || frm.doc.name]),
				fields: [
					{ fieldname: "from_date", fieldtype: "Date", label: __("From Date"), reqd: 1, default: frappe.datetime.add_days(frappe.datetime.get_today(), -7) },
					{ fieldname: "to_date", fieldtype: "Date", label: __("To Date"), reqd: 1, default: frappe.datetime.add_days(frappe.datetime.get_today(), -1) },
				],
				primary_action_label: __("Reprocess"),
				primary_action(values) {
					frappe.call({ method: "b4mattendance.api.reprocess_attendance", args: { ...values, employee: frm.doc.name } })
						.then(({ message }) => { d.hide(); frappe.show_alert({ message, indicator: "green" }); });
				},
			});
			d.show();
		}, __("Actions"));
		frm.add_custom_button(__("Biometric Punches"), () =>
			frappe.set_route("List", "Biometric Punch", { employee: frm.doc.name }), __("View"));
	},
});
