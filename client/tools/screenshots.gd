extends Node
## 逐界面截图工具：`bash client/tools/shots.sh [输出目录]`
##
## 用途：肉眼核对布局（字号缩放、按钮尺寸、战场比例）。**只用于开发/验收**，不参与运行时逻辑。
## 输出文件名 = 界面名。headless（dummy 渲染）拿不到画面，必须给真实渲染后端（Xvfb + OpenGL）。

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
	# 战役第 0 关：**验收基准**（原版真帧 `orig_campaign_play.png` 就是这个状态），
	# 走 App 的真实入口 `_start_level`，数据来自 GwCampaign（docs/118 §7）。
	{"kind": "screen", "name": "PlayScreenCampaign", "after": "PlayScreenCampaign",
		"target": "PlayScreen"},
	{"kind": "screen", "name": "PlayScreenOffset", "after": "PlayScreenOffset",
		"target": "PlayScreen"},
	{"kind": "popup", "name": "ConfirmPlayExitPopUp", "after": "PlayScreen"},
	{"kind": "popup", "name": "ChatPopUp", "after": "PlayScreen"},
	# 补上剩下的 4 个弹窗，让 15 个界面每一个都有一张 1920×1160 的实渲染截图（docs/124 §4）。
	{"kind": "popup", "name": "JoinIpPopUp", "after": "LanLobby"},
	{"kind": "popup", "name": "ConnectingPopUp", "after": "LanLobby"},
	{"kind": "popup", "name": "DisconnectedPopUp", "after": "LanLobby"},
	{"kind": "popup", "name": "EndGamePopUp", "after": "PlayScreen"},
]

func run(_main: Control, out_dir: String) -> int:
	var app_node := get_node_or_null("/root/App")
	if app_node == null:
		return 2
	await _frames(3)
	for t in TARGETS:
		app_node.close_all_popups()
		var name := String(t.name)
		var after := String(t.get("after", ""))
		if after != "":
			await _prepare(app_node, after)
		var target := String(t.get("target", name))
		if String(t.kind) == "screen":
			app_node.show_screen(target)
		else:
			app_node.show_screen(String(t.after))
			app_node.open_popup(name)
		await _frames(4)
		# 战场是自绘的：改尺寸后强刷一次再截，否则会截到旧尺寸那一帧
		if target == "PlayScreen":
			var plane = app_node.screens["PlayScreen"].find_child("GraphwarPlane", true, false)
			if plane != null:
				plane.queue_redraw()
				await _frames(2)
		if target == "PlayScreen" or name == "JoinLevelPopUp":
			_print_geometry(app_node, name)
		await RenderingServer.frame_post_draw
		var img := get_viewport().get_texture().get_image()
		var path := out_dir.path_join(name + ".png")
		var err := img.save_png(path)
		print("shot %s -> %s (%d)" % [name, path, err])
	return 0

## 把状态铺到"看得出内容"的样子（全部走原生 Rust /root/GraphwarRootNode 运行时）。
func _prepare(app_node: Node, screen: String) -> void:
	var root := get_node_or_null("/root/GraphwarRootNode")
	if root == null:
		return
	if screen == "PlayScreen":
		root.call("live_create_host")
		await _frames(6)
		root.call("live_send_add_bot", 25)
		await _frames(6)
		root.call("live_send_start_game")
		await _frames(10)
		for cmd in ["sin(", "x", ")"]:
			root.call("live_key_input", cmd)
	elif screen == "PlayScreenCampaign":
		root.call("live_start_campaign", 0)
		await _frames(10)
	elif screen == "PlayScreenOffset":
		root.call("live_start_campaign", 0)
		await _frames(10)
		for cmd in ["-", "1", "0", "*", "x", "+", "5"]:
			root.call("live_key_input", cmd)
		root.call("live_fire_current")
		await _frames(30)
	elif screen == "GameSetup":
		app_node.command("multiplayer")
		app_node.command("create_game")
		await _frames(6)
		app_node.command("add_bot_2")
		app_node.command("add_bot_4")
		await _frames(6)

## 打印控件几何：`GEOM|snapshot|class|path|visible|x|y|w|h`。
## 用来和原版真帧的同一批节点逐项比（docs/125 §4 的数值表就是这么生成的）。
func _print_geometry(app_node: Node, snapshot: String) -> void:
	var screen: Node = null
	if snapshot == "JoinLevelPopUp":
		screen = app_node.screens.get("JoinLevelPopUp")
	if screen == null:
		screen = app_node.screens.get("PlayScreen")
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
