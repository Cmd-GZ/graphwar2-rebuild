extends SceneTree
## First-run check for the staged player. No gameplay, login or account required.

func _initialize() -> void:
	run.call_deferred()


static func audio_ready() -> bool:
	# Check the cache before loading anything here. A missing Rust load must fail.
	for sound in ["explosion", "squash", "spark", "pop", "unpop"]:
		var path := "res://sounds/%s.mp3" % sound
		if not ResourceLoader.has_cached(path) or not load(path) is AudioStream:
			return false
	# The continuous track is read as PCM from the WAV file, outside ResourceLoader.
	var wav := AudioStreamWAV.load_from_buffer(FileAccess.get_file_as_bytes("res://sounds/humm.wav"))
	return wav != null and wav.get_length() > 0.0


static func main_ready(main: Node) -> bool:
	var plane := main.find_child("GraphwarPlane", true, false) as Control
	return main.is_class("GraphwarRootNode") \
		and not main.has_method("audio_loaded_count") \
		and main.has_method("log") and audio_ready() \
		and main.find_child("MainMenu", true, false) != null \
		and plane != null and plane.clip_contents and plane.get_child_count() >= 3 \
		and plane.get_child(0).is_class("AxisDrawer") \
		and plane.get_child(1).is_class("EntityDrawer") \
		and plane.get_child(2).is_class("EffectDrawer") \
		and load("res://basic_soldier.svg") is Texture2D \
		and load("res://assets/button_font.res") is Font


func run() -> void:
	var ok := false
	if ClassDB.class_exists("GraphwarRootNode"):
		if DisplayServer.get_name() == "headless" and mini(root.size.x, root.size.y) < 100:
			root.size = Vector2i(1920, 1160)
		var packed := load("res://scenes/main.tscn") as PackedScene
		if packed:
			var main := packed.instantiate()
			root.add_child(main)
			await process_frame
			await process_frame
			ok = main_ready(main)
			main.queue_free()
			await process_frame
			await process_frame
	if ok:
		print("GW2_CLIENT_READY")
	else:
		push_error("Could not load the Rust client, main scene, textures, font or audio.")
	quit(0 if ok else 1)
