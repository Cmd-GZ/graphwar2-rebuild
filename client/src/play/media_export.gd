class_name GwMediaExportController
extends RefCounted
## Rendering/codec bridge, not an original source module.
## Windows root process RVA 0x1c5cb0 captures the PlayScreen viewport after a
## render wait. Replay state and both checkpoint tables remain owned by play.

var busy := false
var _cancel_requested := false


func cancel() -> void:
	_cancel_requested = true


func execute(play: Control, command: String, path_override := "") -> Dictionary:
	if busy:
		return {"ok": false, "error": "A media export is already in progress."}
	if command not in ["save_screenshot", "save_summary", "save_clip"]:
		return {"ok": false, "error": "Unknown media export command."}
	busy = true
	_cancel_requested = false
	var codec := GwMediaExport.new()
	var result: Dictionary
	if command == "save_screenshot":
		await _wait_for_image(play)
		var image := _capture_image(play)
		if _cancelled(play):
			result = {"ok": false, "cancelled": true, "error": "Media export cancelled."}
		elif image == null or image.is_empty():
			result = {"ok": false, "error": "The screen image is not available."}
		else:
			var path := path_override if path_override != "" else String(GwMediaExport.media_path("png"))
			result = codec.save_screenshot(image, path)
	else:
		result = await _record_video(play, codec, command == "save_summary", path_override)
	busy = false
	return result


func _record_video(play: Control, codec: GwMediaExport, summary: bool, path_override: String) -> Dictionary:
	# begin owns pause/navigation/control visibility/audio. There is no second
	# replay clock or checkpoint scan in the media controller.
	var plan: Dictionary = play.call("media_export_begin", summary)
	if not bool(plan.get("ok", false)):
		return plan
	var target := int(plan.end_tick)
	# Export silence is temporary; the user's persisted mute setting is unchanged.
	var master_bus := AudioServer.get_bus_index("Master")
	var was_muted := AudioServer.is_bus_mute(master_bus)
	AudioServer.set_bus_mute(master_bus, true)
	var result: Dictionary = {"ok": false, "error": "No video frames were recorded."}
	var started := false
	while true:
		if _cancelled(play):
			result = {"ok": false, "cancelled": true, "error": "Media export cancelled."}
			break
		await _wait_for_image(play)
		if _cancelled(play):
			result = {"ok": false, "cancelled": true, "error": "Media export cancelled."}
			break
		var image := _capture_image(play)
		if image == null or image.is_empty():
			result = {"ok": false, "error": "The screen image is not available."}
			break
		if not started:
			if not codec.start_video(image.get_width(), image.get_height(), summary):
				result = {"ok": false, "error": String(codec.error())}
				break
			started = true
		if not codec.add_frame(image):
			result = {"ok": false, "error": String(codec.error())}
			break
		var state: Dictionary = play.call("replay_state")
		var tick := int(state.tick)
		# Capture before testing the boundary, as in 0x1c6e89: end is inclusive.
		if tick >= target:
			var path := path_override if path_override != "" else String(GwMediaExport.media_path("mp4"))
			result = codec.write_video(path)
			break
		if not bool(play.call("media_export_step", summary)):
			result = {"ok": false, "error": "The replay cannot advance to the export boundary."}
			break
	if is_instance_valid(play):
		play.call("media_export_end")
	AudioServer.set_bus_mute(master_bus, was_muted)
	return result


func _cancelled(play: Control) -> bool:
	return _cancel_requested or not is_instance_valid(play) \
		or not play.is_inside_tree() or not play.is_visible_in_tree()


func _wait_for_image(play: Control) -> void:
	if not is_instance_valid(play) or not play.is_inside_tree():
		return
	await play.get_tree().process_frame
	await RenderingServer.frame_post_draw


func _capture_image(play: Control) -> Image:
	if not is_instance_valid(play) or not play.is_inside_tree():
		return null
	return play.get_viewport().get_texture().get_image()
