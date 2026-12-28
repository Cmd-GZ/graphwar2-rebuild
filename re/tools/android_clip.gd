extends Node
## Synthetic replay fixture. Never inspect media outside this test app's own directories.

const MP4 = preload("res://clip_mp4.gd")
const RECORDING := "user://replays/1767225600"
const ANDROID_PICTURES := "/storage/emulated/0/Android/data/org.gw2rebuild.smoke/files/Pictures"
const LIMIT := 16 * 1024 * 1024
var main: Node


func _fail(stage: String) -> void:
	print("GW2_CLIP_FAILED ", stage)
	get_tree().quit(2)


func _button(text: String) -> BaseButton:
	for button in main.find_children("*", "GraphwarButton", true, false):
		if button.input_text == text and button.is_visible_in_tree() and not button.disabled:
			return button
	return null


func _seed() -> bool:
	var folder := RECORDING.get_base_dir()
	if not DirAccess.dir_exists_absolute(folder):
		if DirAccess.make_dir_recursive_absolute(folder) != OK:
			return false
	var dir := DirAccess.open(folder)
	if not dir or not dir.get_files().is_empty() or not dir.get_directories().is_empty():
		return false
	var lines := JSON.stringify({"tick": 10, "event": {"GameNameInfo": {"game_name": "Test"}}}) + "\n"
	for tick in [11, 14, 16, 18]:
		var state := "ExecutingResults" if tick == 11 or tick == 16 else "WaitingForFunctions"
		var msg := {"GameStateInfo": {"game_state": state}}
		lines += JSON.stringify({"tick": tick, "event": msg}) + "\n"
	var file := FileAccess.open(RECORDING, FileAccess.WRITE)
	if not file:
		return false
	var bytes := lines.to_utf8_buffer().compress(FileAccess.COMPRESSION_GZIP)
	var wrote := file.store_buffer(bytes)
	file.close()
	return wrote and bytes.size() > 0


func _ready() -> void:
	if OS.get_name() != "Android":
		return
	for frame in 9:
		await get_tree().process_frame
	main = get_tree().current_scene
	if not main or not main.is_class("GraphwarRootNode") or not _button("replay"):
		return _fail("root")
	var holder := main.get_node_or_null("Android_mediastore_holder")
	if not holder or Engine.has_singleton("GodotAndroidMediaStorePlugin") or holder.get("android_mediastore") != null:
		return _fail("album_bridge")
	var base := OS.get_system_dir(OS.SYSTEM_DIR_PICTURES, false)
	if base != ANDROID_PICTURES:
		return _fail("pictures_scope")
	var output := base.path_join("Graphwar")
	if DirAccess.dir_exists_absolute(output):
		return _fail("output_exists")
	if not _seed():
		return _fail("seed")
	print("GW2_CLIP_SEEDED events=5 scoped=1 gallery=0")
	_button("replay").emit_signal("pressed")
	var box := main.find_child("ReplaysContainer", true, false)
	if not box:
		return _fail("container")
	for frame in 180:
		await get_tree().process_frame
		if box.get_child_count() > 0:
			break
	for frame in 3:
		await get_tree().process_frame
	if box.get_child_count() != 1:
		return _fail("replay_count")
	var play := box.get_child(0).find_child("PlayReplayButton", true, false) as BaseButton
	if not play or not play.is_visible_in_tree() or play.disabled:
		return _fail("play_button")
	play.emit_signal("pressed")
	for frame in 5:
		await get_tree().process_frame
	var screen := main.find_child("PlayScreen", true, false) as CanvasItem
	if not screen or not screen.is_visible_in_tree():
		return _fail("play_screen")
	for key in ["⏭", "⏮︎"]:
		var button := _button(key)
		if not button:
			return _fail("navigation")
		button.emit_signal("pressed")
		for frame in 9:
			await get_tree().process_frame
	var clip := _button("save_clip")
	if not clip or Engine.has_singleton("GodotAndroidMediaStorePlugin") or holder.get("android_mediastore") != null:
		return _fail("clip_button")
	var size := get_viewport().get_texture().get_size()
	print("GW2_CLIP_START ", int(size.x), "x", int(size.y))
	var issued := Engine.get_process_frames()
	clip.emit_signal("pressed")
	# Count the UI interval separately from the samples in the finished file.
	var hidden_frames := 0
	for frame in 180:
		await get_tree().process_frame
		if not clip.is_visible_in_tree():
			hidden_frames += 1
		elif hidden_frames > 0 and DirAccess.dir_exists_absolute(output):
			break
	if hidden_frames == 0 or not clip.is_visible_in_tree() or clip.disabled:
		return _fail("writer_state")
	var dir := DirAccess.open(output)
	if not dir:
		return _fail("output")
	var files := dir.get_files()
	if files.size() != 1 or not files[0].begins_with("graphwar_") or not files[0].ends_with(".mp4"):
		return _fail("filename")
	var path := output.path_join(files[0])
	var file := FileAccess.open(path, FileAccess.READ)
	if not file or file.get_length() <= 0 or file.get_length() > LIMIT:
		return _fail("length")
	var length := file.get_length()
	var data := file.get_buffer(length)
	file.close()
	if data.size() != length:
		return _fail("short_read")
	var info := MP4.inspect(data)
	if not info.ok:
		return _fail("mp4_" + str(info.reason))
	if info.width != int(size.x) + (int(size.x) % 2) or info.height != int(size.y) + (int(size.y) % 2):
		return _fail("viewport")
	info["digest"] = FileAccess.get_sha256(path)
	info["hidden_frames"] = hidden_frames
	info["elapsed_frames"] = Engine.get_process_frames() - issued
	if dir.remove(files[0]) != OK or DirAccess.remove_absolute(RECORDING) != OK:
		return _fail("cleanup")
	if FileAccess.file_exists(RECORDING) or not dir.get_files().is_empty():
		return _fail("leftovers")
	print("GW2_CLIP_RESULT ", JSON.stringify(info))
	get_tree().quit(0)
