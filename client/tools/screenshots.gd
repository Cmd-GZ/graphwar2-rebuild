extends Node
## 逐界面截图工具：`bash client/tools/shots.sh [输出目录]`
##
## 用途：肉眼核对布局（字号缩放、按钮尺寸、战场比例）。**只用于开发/验收**，不参与运行时逻辑。
## 输出文件名 = 界面名。headless（dummy 渲染）拿不到画面，必须给真实渲染后端（Xvfb + OpenGL）。

const SHOT_SIZE := Vector2i(1280, 720)
const HOST_ROOM := preload("res://tools/host_room.gd")
const POPUPS := [
	"ChatPopUp", "JoinIpPopUp", "ConnectingPopUp", "DisconnectedPopUp",
	"JoinLevelPopUp", "AddBotPopUp", "EndGamePopUp", "ConfirmPlayExitPopUp",
]

const TARGETS := [
	{"kind": "screen", "name": "MainMenu"},
	{"kind": "screen", "name": "Campaign"},
	{"kind": "popup", "name": "JoinLevelPopUp", "after": "Campaign"},
	{"kind": "screen", "name": "LanLobby"},
	{"kind": "screen", "name": "GameSetup", "after": "GameSetup"},
	{"kind": "popup", "name": "AddBotPopUp", "after": "GameSetup"},
	{"kind": "screen", "name": "PlayerScreen"},
	{"kind": "screen", "name": "ReplayLobby"},
	{"kind": "screen", "name": "PlayScreen", "after": "PlayScreen"},
	{"kind": "screen", "name": "PlayScreenCampaign", "after": "PlayScreenCampaign",
		"target": "PlayScreen"},
	{"kind": "screen", "name": "PlayScreenOffset", "after": "PlayScreenOffset",
		"target": "PlayScreen"},
	{"kind": "popup", "name": "ConfirmPlayExitPopUp", "after": "PlayScreen"},
	{"kind": "popup", "name": "ChatPopUp", "after": "PlayScreen"},
	{"kind": "popup", "name": "JoinIpPopUp", "after": "LanLobby"},
	{"kind": "popup", "name": "ConnectingPopUp", "after": "LanLobby"},
	{"kind": "popup", "name": "DisconnectedPopUp", "after": "LanLobby"},
	{"kind": "popup", "name": "EndGamePopUp", "after": "PlayScreen"},
]

func _screen(root_node: Node, screen_name: String) -> Control:
	var sc := root_node.get_node_or_null("VBoxContainer/ScreensControl")
	return sc.get_node_or_null(screen_name) as Control if sc != null else null

func _close_all_popups(root_node: Node) -> void:
	for p in POPUPS:
		root_node.call("set_screen_visible", p, false)

func run(main_root: Node, out_dir: String) -> int:
	var root_node := main_root if main_root != null else get_node_or_null("/root/GraphwarRootNode")
	if root_node == null:
		return 2
	await _frames(3)
	var stack := root_node.get_node("VBoxContainer") as Control
	var safe := DisplayServer.get_display_safe_area().size
	if not stack.size.is_equal_approx(Vector2(SHOT_SIZE)) or safe.x < SHOT_SIZE.x or safe.y < SHOT_SIZE.y:
		push_error("Unexpected main scene size %s or display area %s" % [stack.size, safe])
		return 2
	for t in TARGETS:
		_close_all_popups(root_node)
		var name := String(t.name)
		var after := String(t.get("after", ""))
		if after != "" and not await _prepare(root_node, after):
			push_error("Failed to prepare " + name)
			return 2
		var target := String(t.get("target", name))
		if String(t.kind) == "screen":
			root_node.call("show_screen", target)
		else:
			root_node.call("show_screen", String(t.after))
			root_node.call("show_pop_up", name)
		await _frames(4)
		if target == "PlayScreen":
			var play_scr := _screen(root_node, "PlayScreen")
			var plane = play_scr.find_child("GraphwarPlane", true, false) if play_scr != null else null
			if plane != null:
				plane.queue_redraw()
				await _frames(2)
		if target == "PlayScreen" or name == "JoinLevelPopUp":
			_print_geometry(root_node, name)
		await RenderingServer.frame_post_draw
		var img := get_viewport().get_texture().get_image()
		if img == null or img.get_size() != SHOT_SIZE:
			push_error("Unexpected screenshot size for " + name)
			return 2
		var path := out_dir.path_join(name + ".png")
		var err := img.save_png(path)
		print("shot %s -> %s (%d)" % [name, path, err])
		if err != OK:
			return err
	return 0

## Exercise the same subscribers and deferred refresh as a real button.
func _press_buttons(root: Node, commands: Array) -> void:
	var buttons := {}
	for button in _screen(root, "PlayScreen").find_children("*", "GraphwarButton", true, false):
		buttons[button.input_text] = button
	for command in commands:
		buttons[command].emit_signal("pressed")
	await _frames(2)

## 把状态铺到"看得出内容"的样子（全部走原生 Rust /root/GraphwarRootNode 运行时）。
func _prepare(root: Node, screen: String) -> bool:
	if screen == "PlayScreen":
		if int(root.call("live_create_host")) <= 0 or not await HOST_ROOM.wait_for_roster(root, 1):
			return false
		if not root.call("live_send_add_bot", 25) or not await HOST_ROOM.wait_for_roster(root, 2):
			return false
		if not root.call("live_send_start_game"):
			return false
		var deadline := Time.get_ticks_msec() + 5000
		while not _screen(root, "PlayScreen").is_visible_in_tree():
			if Time.get_ticks_msec() >= deadline:
				return false
			await get_tree().process_frame
		await _press_buttons(root, ["sin(", "x", ")"])
	elif screen == "PlayScreenCampaign":
		root.call("live_start_campaign", 0)
		await _frames(10)
	elif screen == "PlayScreenOffset":
		root.call("live_start_campaign", 0)
		await _frames(10)
		await _press_buttons(root, ["-", "1", "0", "*", "x", "+", "5"])
		root.call("live_fire_current")
		await _frames(30)
	elif screen == "GameSetup":
		root.call("dispatch_button_command", "multiplayer")
		root.call("dispatch_button_command", "create_game")
		if not await HOST_ROOM.wait_for_roster(root, 1):
			return false
		root.call("dispatch_button_command", "add_bot_2")
		root.call("dispatch_button_command", "add_bot_4")
		return await HOST_ROOM.wait_for_roster(root, 3)
	return true

## 打印控件几何：`GEOM|snapshot|class|path|visible|x|y|w|h`。
func _print_geometry(root_node: Node, snapshot: String) -> void:
	var screen: Node = null
	if snapshot == "JoinLevelPopUp":
		screen = _screen(root_node, "JoinLevelPopUp")
	if screen == null:
		screen = _screen(root_node, "PlayScreen")
	if screen == null:
		return
	var stack: Array = [screen]
	while not stack.is_empty():
		var n: Node = stack.pop_back()
		if n is Control:
			var c := n as Control
			print("GEOM|%s|%s|%s|%d|%.1f|%.1f|%.1f|%.1f" % [snapshot, c.get_class(),
				String(c.get_path()), 1 if c.visible else 0,
				c.global_position.x, c.global_position.y, c.size.x, c.size.y])
		for ch in n.get_children():
			stack.append(ch)

func _frames(n: int) -> void:
	for i in n:
		await get_tree().process_frame
