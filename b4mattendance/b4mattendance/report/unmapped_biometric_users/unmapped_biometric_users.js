frappe.query_reports["Unmapped Biometric Users"] = {
	filters: [],
	onload(report) {
		report.page.add_inner_button(__("Reprocess Queue"), () =>
			frappe.call({ method: "b4mattendance.api.process_queue", freeze: true }).then(() => report.refresh()));
	},
};
