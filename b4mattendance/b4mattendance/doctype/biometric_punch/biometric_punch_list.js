frappe.listview_settings["Biometric Punch"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = { Pending: "orange", Processed: "green", Duplicate: "blue", Unmapped: "yellow", Ignored: "gray", Failed: "red" };
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
	onload(listview) {
		listview.page.add_actions_menu_item(__("Reprocess"), () => {
			const names = listview.get_checked_items(true);
			if (!names.length) return;
			frappe.call({ method: "b4mattendance.api.reprocess_punches", args: { names }, freeze: true }).then(({ message }) => {
				frappe.show_alert({ message: __("Processed {0}, failed {1}, unmapped {2}", [message.processed, message.failed, message.unmapped]), indicator: "green" });
				listview.refresh();
			});
		});
		listview.page.add_inner_button(__("Process Queue"), () =>
			frappe.call({ method: "b4mattendance.api.process_queue", freeze: true }).then(() => listview.refresh()));
	},
};
