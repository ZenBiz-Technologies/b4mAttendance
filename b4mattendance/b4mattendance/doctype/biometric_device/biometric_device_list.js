frappe.listview_settings["Biometric Device"] = {
	add_fields: ["status", "enabled"],
	get_indicator(doc) {
		if (!doc.enabled) return [__("Disabled"), "gray", "enabled,=,0"];
		return { Online: [__("Online"), "green", "status,=,Online"], Offline: [__("Offline"), "red", "status,=,Offline"] }[doc.status]
			|| [__("Unknown"), "gray", "status,=,Unknown"];
	},
};
