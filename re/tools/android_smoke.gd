extends Node
## Test autoload. No account, playthrough, or external service required.

const Checks = preload("res://smoke.gd")


func _init() -> void:
	OS.set_environment("GW2_BROKER_ADDR", "off")
	OS.set_environment("GW2_CRASH_REPORTS", "off")
	print("GW2_SMOKE_FLAGS broker=", OS.get_environment("GW2_BROKER_ADDR"),
		" crash=", OS.get_environment("GW2_CRASH_REPORTS"))


func _ready() -> void:
	for _frame in range(5):
		await get_tree().process_frame
	var main := get_tree().current_scene
	var ok := main != null and ClassDB.class_exists("GraphwarRootNode") \
		and Checks.main_ready(main)
	var result := "GW2_SMOKE_READY" if ok else "GW2_SMOKE_FAILED"
	print(result, " ", OS.get_name(), " ", Engine.get_architecture_name(),
		" frame=", Engine.get_process_frames())
	if DisplayServer.get_name() == "headless":
		get_tree().quit(0 if ok else 2)
