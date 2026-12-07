frappe.ui.form.on("Biometric Punch", {
	refresh(frm) {
		if (["Failed", "Unmapped", "Ignored", "Pending"].includes(frm.doc.status)) {
			frm.add_custom_button(__("Reprocess"), () =>
				frappe.call({ method: "b4mattendance.api.reprocess_punches", args: { names: [frm.doc.name] }, freeze: true })
					.then(() => frm.reload_doc()));
		}
	},
});
