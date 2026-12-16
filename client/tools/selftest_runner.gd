extends SceneTree
## Thin test/dump/screenshot SceneTree launcher for the pure original `res://scenes/main.tscn`
## (`GraphwarRootNode`). Lives strictly under `client/tools/` — zero runtime code in `client/src/`.
##
## Usage:
##   godot --headless --path client --script res://tools/selftest_runner.gd -- --selftest
##   godot --headless --path client --script res://tools/selftest_runner.gd -- --dump-tree
##   xvfb-run -a godot --path client --script res://tools/selftest_runner.gd -- --shots=<dir>

const MAIN_SCENE_PATH := "res://scenes/main.tscn"
const ASSETS_MANIFEST := "res://assets/MANIFEST.tsv"
const KERNEL_CLASS := "GW2Rebuild"
const CLIENT_VERSION := "0.1.0"

func _initialize() -> void:
	_run.call_deferred()

## Godot's dummy display can start at 64×64. Size the test window before
## mounting the full scene so the extra-button containers can settle.
static func prepare_window(window: Window) -> void:
	if DisplayServer.get_name() == "headless" and mini(window.size.x, window.size.y) < 100:
		window.size = Vector2i(1920, 1160)

func _run() -> void:
	prepare_window(root)

	var scene: PackedScene = load(MAIN_SCENE_PATH)
	if scene == null:
		printerr("[gw2/runner] failed to load %s" % MAIN_SCENE_PATH)
		quit(2)
		return

	var main_root: Node = scene.instantiate()
	root.add_child(main_root)

	var args := OS.get_cmdline_user_args()
	var code := 0
	var shots_dir := ""
	if args.has("--dump-tree"):
		code = await _dump_tree(main_root)
	elif args.has("--selftest"):
		code = await _run_selftest(main_root)
	else:
		for a in args:
			if a.begins_with("--shots="):
				shots_dir = a.substr(8)
				break
		if shots_dir != "":
			code = await _take_screenshots(main_root, shots_dir)
		else:
			code = await _run_selftest(main_root)

	if is_instance_valid(main_root):
		if main_root.has_method("live_disconnect"):
			main_root.call("live_disconnect")
		if main_root.has_method("lan_stop"):
			main_root.call("lan_stop")
		if main_root.has_method("stop_broker"):
			main_root.call("stop_broker")
		if shots_dir != "":
			main_root.call("audio_stop_all")
		main_root.queue_free()
	if shots_dir != "":
		# Let the mixer retire the final SoldierInfo pop after disconnecting.
		await create_timer(0.2).timeout
	await process_frame
	await process_frame
	quit(code)

static func project_dump_line() -> String:
	var stretch := String(ProjectSettings.get_setting("display/window/stretch/mode", "disabled"))
	return "@@PROJECT version=%s stretch_mode=%s viewport=%dx%d mode=%d" % [
		String(ProjectSettings.get_setting("application/config/version", "")),
		stretch,
		int(ProjectSettings.get_setting("display/window/size/viewport_width", 0)),
		int(ProjectSettings.get_setting("display/window/size/viewport_height", 0)),
		int(ProjectSettings.get_setting("display/window/size/mode", 0)),
	]

static func kernel_dump_line() -> String:
	var available := false
	var has_hit_test := false
	var methods := PackedStringArray()
	var note := "内核未加载（ClassDB 里没有 %s）" % KERNEL_CLASS
	if ClassDB.class_exists(KERNEL_CLASS):
		var obj: Object = ClassDB.instantiate(KERNEL_CLASS)
		if obj != null:
			for m in obj.get_method_list():
				var n := String(m.name)
				if not n.begins_with("_"):
					methods.append(n)
			has_hit_test = methods.has("hit_test")
			available = methods.has("path_calculate")
			note = "内核 %s 已加载" % KERNEL_CLASS
	return "@@KERNEL available=%d hit_test=%d methods=%s note=%s" % [
		int(available),
		int(has_hit_test),
		",".join(methods),
		note.replace("\n", " "),
	]

func _dump_tree(main_root: Node) -> int:
	await process_frame
	await process_frame
	print(project_dump_line())
	print(kernel_dump_line())
	print("@@TREE_BEGIN")
	_dump_node(main_root, "")
	print("@@TREE_END")
	return 0

func _dump_node(node: Node, prefix: String) -> void:
	var path := prefix + "/" + String(node.name) if prefix != "" else String(node.name)
	var kind := node.get_class()
	var vis := "-"
	if node is CanvasItem:
		vis = "1" if (node as CanvasItem).visible else "0"
		if node.is_inside_tree():
			vis += "1" if (node as CanvasItem).is_visible_in_tree() else "0"
	var text := ""
	if "text" in node:
		text = String(node.get("text")).replace("\n", "\\n").replace("|", "¦")
	var extra := ""
	if node is Control:
		var c := node as Control
		extra += " rect=%s+%s" % [str(c.position.round()), str(c.size.round())]
	if kind == "GraphwarButton":
		var inp := String(node.get("input_text"))
		if inp != "":
			extra += " cmd=%s" % inp
		var long_inp := String(node.get("long_press_input_text"))
		if long_inp != "":
			extra += " long_cmd=%s" % long_inp
		if node is BaseButton and (node as BaseButton).disabled:
			extra += " disabled"
	print("@@%s|%s|%s|%s|%s" % [path, kind, vis, text, extra])
	for child in node.get_children():
		_dump_node(child, path)

func _run_selftest(main_root: Node) -> int:
	var watchdog := create_timer(120.0)
	watchdog.timeout.connect(func():
		print("@@SELFTEST_TIMEOUT")
		quit(3)
	)
	var script: GDScript = load("res://tools/selftest.gd")
	if script == null:
		print("@@SELFTEST_LOAD_FAILED")
		return 2
	var runner: Node = script.new()
	if runner == null or not runner.has_method("run"):
		print("@@SELFTEST_BAD_RUNNER")
		if runner != null:
			runner.free()
		return 2
	root.add_child(runner)
	var code: int = await runner.run(main_root)
	runner.queue_free()
	await process_frame
	print("@@SELFTEST_DONE code=%d" % code)
	return code

func _take_screenshots(main_root: Node, out_dir: String) -> int:
	DirAccess.make_dir_recursive_absolute(out_dir)
	var runner: Node = load("res://tools/screenshots.gd").new()
	root.add_child(runner)
	var code: int = await runner.call("run", main_root, out_dir)
	runner.queue_free()
	await process_frame
	print("@@SHOTS_DONE code=%d dir=%s" % [code, out_dir])
	return code
