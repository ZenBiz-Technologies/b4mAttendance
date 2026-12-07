frappe.ui.form.on("Employee", {
	refresh(frm) {
		if (frm.is_new() || !frappe.user.has_role(["System Manager", "HR Manager"])) return;
		frm.add_custom_button(__("Push to Biometric"), () =>
			frappe.call({ method: "b4mattendance.api.push_employee", args: { employee: frm.doc.name }, freeze: true })
				.then(({ message }) => {
					frappe.show_alert({ message: __("Biometric push: {0}", [(message || []).flat().join(", ") || __("nothing enabled")]), indicator: "green" });
					frm.reload_doc();
				}), __("Actions"));
		frm.add_custom_button(__("Biometric Punches"), () =>
			frappe.set_route("List", "Biometric Punch", { employee: frm.doc.name }), __("View"));
	},
});
