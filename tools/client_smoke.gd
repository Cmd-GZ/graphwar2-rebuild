extends SceneTree
## First-run check for the staged player. No gameplay, login or account required.

func _initialize() -> void:
	run.call_deferred()


func run() -> void:
	var ok := false
	if ClassDB.class_exists("GraphwarRootNode"):
		var packed := load("res://scenes/main.tscn") as PackedScene
		if packed:
			var main := packed.instantiate()
			root.add_child(main)
			await process_frame
			await process_frame
			var plane := main.find_child("GraphwarPlane", true, false) as Control
			ok = main.is_class("GraphwarRootNode") \
				and main.has_method("audio_loaded_count") \
				and int(main.call("audio_loaded_count")) == 6 \
				and main.find_child("MainMenu", true, false) != null \
				and plane != null and plane.clip_contents and plane.get_child_count() >= 3 \
				and plane.get_child(0).is_class("AxisDrawer") \
				and plane.get_child(1).is_class("EntityDrawer") \
				and plane.get_child(2).is_class("EffectDrawer") \
				and load("res://assets/basic_soldier.ctex") is Texture2D \
				and load("res://assets/button_font.res") is Font
			main.queue_free()
			await process_frame
			await process_frame
	if ok:
		print("GW2_CLIENT_READY")
	else:
		push_error("Could not load the Rust client, main scene, textures, font or audio.")
	quit(0 if ok else 1)
