extends SceneTree
## GwNetConsts, the isolated GwFunctionEdit bridge and physical input in a
## GraphwarFunctionInput. See tools/function_input_oracle.py for the ELF trace.
## godot --headless --path client --script res://tools/truth_fixes_probe.gd

var _checks := 0
var _fail := 0

func ok(cond: bool, what: String) -> void:
	_checks += 1
	if cond:
		print("ok   %s" % what)
	else:
		_fail += 1
		print("FAIL %s" % what)

func _initialize() -> void:
	print("== GwNetConsts / GwFunctionEdit 在 ClassDB 里吗 ==")
	ok(ClassDB.class_exists("GwNetConsts"), "ClassDB 有 GwNetConsts")
	ok(ClassDB.class_exists("GwFunctionEdit"), "ClassDB 有 GwFunctionEdit")

	if ClassDB.class_exists("GwNetConsts"):
		var p: Dictionary = ClassDB.instantiate("GwNetConsts").call("provenance")
		print("     provenance = ", p)
		ok(absf(float(ClassDB.instantiate("GwNetConsts").call("connect_timeout_secs")) - 30.0) < 0.0001,
			"connect_timeout_secs = 30（实际 %s）" % str(ClassDB.instantiate("GwNetConsts").call("connect_timeout_secs")))
		ok(int(ClassDB.instantiate("GwNetConsts").call("entry_ttl_ms")) == 10000,
			"entry_ttl_ms = 10000（实际 %s）" % str(ClassDB.instantiate("GwNetConsts").call("entry_ttl_ms")))
		ok(absf(float(ClassDB.instantiate("GwNetConsts").call("broadcast_period_secs")) - 1.0) < 0.0001,
			"broadcast_period_secs = 1")

	print("== ① 连接超时从 Rust 真值取（link.gd 已随 Wave 4 Slice 3A 退役）==")
	ok(not FileAccess.file_exists("res://src/net/link.gd"), "旧仿制 link.gd 已退役")
	var clink: Object = ClassDB.instantiate("GwClientLink")
	ok(clink != null and absf(float(clink.call("timeout_secs")) - 30.0) < 0.0001,
		"GwClientLink.timeout_secs == 30 s（不再是 3 s）")

	print("== ② LAN 广播 TTL 从 Rust 真值取（discovery.gd 与 GwLanV6 已随 Batch 3C 退役）==")
	ok(not ClassDB.class_exists("GwLanV6"), "旧桥类 GwLanV6 已退役，不再注册在 ClassDB")
	ok(int(ClassDB.instantiate("GwNetConsts").call("entry_ttl_ms")) == 10000,
		"Rust LAN ENTRY_TTL_SECS == 10000 ms（不再是旧 .gd 里的 12000 ms）")


	print("== ③ 编辑规则（GwFunctionEdit.apply_command ← Rust Buffer） ==")
	if ClassDB.class_exists("GwFunctionEdit"):
		var c = ClassDB.instantiate("GwFunctionEdit")
		var r: Dictionary = c.call("apply_command", "sin(x)", 4, "(", 128)
		ok(String(r["text"]) == "sin((x)" and int(r["caret"]) == 5, "插入 '(' @4 ⇒ sin((x), caret 5（实际 %s / %d）" % [r["text"], r["caret"]])
		r = c.call("apply_command", "sin(x)", 4, "⌫", 128)
		ok(String(r["text"]) == "sinx)" and int(r["caret"]) == 3, "⌫ @4 ⇒ sinx), caret 3（实际 %s / %d）" % [r["text"], r["caret"]])
		r = c.call("apply_command", "sin(x)", 4, "⌦", 128)
		ok(String(r["text"]) == "sin()" and int(r["caret"]) == 4, "⌦ @4 ⇒ sin(), caret 4（实际 %s / %d）" % [r["text"], r["caret"]])
		r = c.call("apply_command", "sin(x)", 4, "C", 128)
		ok(String(r["text"]) == "" and int(r["caret"]) == 0, "C ⇒ 清空")
		r = c.call("apply_command", "abc", 3, "d", 3)
		ok(bool(r["rejected"]) and String(r["text"]) == "abc", "长度上限 3 ⇒ rejected 且文本不动")
		# 与 0x4fedc0 共享的带 ^ 前缀插入
		ok(String(c.call("key_text", 0x00E2, 0)) == "^a", "â ⇒ ^a（0x4ff227）")
		ok(String(c.call("key_text", 0x00B2, 0)) == "^2", "² ⇒ ^2")
		ok(String(c.call("key_text", 0x0177, 0)) == "^y", "ŷ ⇒ ^y")
		ok(int(c.call("provenance").get("composed_fold_count", 0)) == 43, "折叠表 43 条")

	print("== ③' 活体 Rust GraphwarFunctionInput 按键映射（keyboard_input.gd / function_input.gd 已随 Wave 4 Slice 2 退役） ==")
	ok(not FileAccess.file_exists("res://src/play/keyboard_input.gd"), "旧仿制 keyboard_input.gd 已退役")
	ok(not FileAccess.file_exists("res://src/play/function_input.gd"), "旧仿制 function_input.gd 已退役")
	var fi := ClassDB.instantiate("GraphwarFunctionInput") as LineEdit
	root.add_child(fi)
	await process_frame
	fi.editable = true
	fi.grab_focus()
	for sample in [
		[KEY_S, 83, "S"], [KEY_9, 40, "("], [KEY_P, 960, "π"],
		[KEY_BACKSPACE, 0, ""], [KEY_SPACE, 32, " "], [94, 0, "^"],
		[KEY_A, 0xe2, "^a"], [KEY_UP, 0, ""],
	]:
		fi.text = "a" if sample[0] == KEY_BACKSPACE else ""
		fi.caret_column = fi.text.length()
		var key := InputEventKey.new()
		key.pressed = true
		key.keycode = sample[0]
		key.key_label = sample[0]
		key.unicode = sample[1]
		root.push_input(key, true)
		ok(fi.text == sample[2], "真实按键 %s，实际 '%s'" % [sample, fi.text])
	fi.queue_free()
	await process_frame

	print("T42PROBE %d passed, %d failed" % [_checks - _fail, _fail])
	quit(1 if _fail > 0 else 0)
