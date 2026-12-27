@tool
extends EditorPlugin
## Keep the literal import paths of precompiled images and fonts without their sources.

class MetadataExport:
	extends EditorExportPlugin

	func _get_name() -> String:
		return "GW2ImportMetadata"

	func _export_begin(_features, _debug, _path, _flags) -> void:
		var files := __IMPORTS__
		for file in files:
			add_file(file, FileAccess.get_file_as_bytes(file), false)
		print("Exported import aliases ", files.size())


var plugin := MetadataExport.new()


func _enter_tree() -> void:
	add_export_plugin(plugin)


func _exit_tree() -> void:
	remove_export_plugin(plugin)
