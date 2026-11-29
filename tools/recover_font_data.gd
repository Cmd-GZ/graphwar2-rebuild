extends SceneTree
## Raw FontFile.data export; run public Godot with an empty --path project.
## godot --headless --path EMPTY_DIR --script tools/recover_font_data.gd -- OUT_DIR FONTDATA...
## Preserves source containers; extracted bytes retain the original font's rights.

func digest(data: PackedByteArray) -> String:
	var context := HashingContext.new()
	context.start(HashingContext.HASH_SHA256)
	context.update(data)
	return context.finish().hex_encode()

func _initialize() -> void:
	var arguments := OS.get_cmdline_user_args()
	if arguments.size() < 2:
		printerr("Usage: -- OUT_DIR FONTDATA...")
		quit(2)
		return
	var directory := arguments[0]
	if DirAccess.make_dir_recursive_absolute(directory) != OK:
		printerr("Cannot create output directory: ", directory)
		quit(1)
		return
	# Keep raw evidence copies outside the project's runtime import scan.
	# Runtime themes use the source .fontdata containers, not these exported files.
	var ignore := FileAccess.open(directory.path_join(".gdignore"), FileAccess.WRITE)
	if ignore == null:
		printerr("Cannot mark font-data export directory: ", directory)
		quit(1)
		return
	ignore.close()
	var rows := PackedStringArray(["# file\tsource_container\tbytes\tsha256\tcontainer_sha256\tmagic"])
	for path in arguments.slice(1):
		var font := ResourceLoader.load(path) as FontFile
		if font == null or font.data.is_empty():
			printerr("FontFile.data is absent: ", path)
			quit(1)
			return
		var data := font.data
		var magic := data.slice(0, 4).hex_encode()
		var extension := ".ttf" if magic == "00010000" else ".otf" if magic == "4f54544f" else ".ttc" if magic == "74746366" else ""
		if extension.is_empty():
			printerr("Unrecognized embedded font magic: ", path, " ", magic)
			quit(1)
			return
		var filename := path.get_file().get_basename() + extension
		var output := FileAccess.open(directory.path_join(filename), FileAccess.WRITE)
		if output == null:
			printerr("Cannot write extracted font: ", filename)
			quit(1)
			return
		output.store_buffer(data)
		output.close()
		rows.append("%s\t%s\t%d\t%s\t%s\t%s" % [filename, path.get_file(), data.size(), digest(data), digest(FileAccess.get_file_as_bytes(path)), magic])
		print("FONT_DATA ", rows[-1])
	var manifest := FileAccess.open(directory.path_join("FONT_DATA_MANIFEST.tsv"), FileAccess.WRITE)
	if manifest == null:
		printerr("Cannot write font-data manifest")
		quit(1)
		return
	manifest.store_string("\n".join(rows) + "\n")
	manifest.close()
	print("FONT_DATA_RECOVERY ", rows.size() - 1, " raw payloads; source containers unchanged")
	quit(0)
