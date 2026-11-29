extends SceneTree
## Native Windows update_sizes formula and both active input receivers.
## Run after building/importing the current extension.

var checks := 0
var failures := 0

func _initialize() -> void:
	call_deferred("_run")

func expect(ok: bool, text: String) -> void:
	checks += 1
	if not ok:
		failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", text])

func _run() -> void:
	root.size = Vector2i(1920, 1080)
	await process_frame
	# Expectations are manual applications of the original f32 byte-length formula.
	expect(GwFunctionEdit.font_size("", 100.0, 1920.0) == 64, "empty text uses viewport integer width divided by 30")
	expect(GwFunctionEdit.font_size("x".repeat(100), 550.0, 1920.0) == 10, "100 ASCII bytes shrink to fontsize 10")
	expect(GwFunctionEdit.font_size("π".repeat(50), 550.0, 1920.0) == 10, "UTF-8 byte length, not Unicode character count, controls shrink")
	expect(GwFunctionEdit.font_size("x", 0.0, 1920.0) == 0, "original zero-width branch has no invented minimum font size")
	var native := ClassDB.instantiate("GraphwarFunctionInput") as LineEdit
	root.add_child(native)
	native.size = Vector2(550, 100)
	await process_frame
	native.text = "π".repeat(50)
	native.text_changed.emit(native.text)
	expect(native.get_theme_font_size("font_size") == GwFunctionEdit.font_size(native.text, native.size.x, native.get_viewport_rect().size.x), "actual native text callback applies the recovered font override")
	var long_size := native.get_theme_font_size("font_size")
	native.text = "x"
	root.size_changed.emit()
	expect(native.get_theme_font_size("font_size") > long_size, "root Window resize callback restores the font when text fits")
	var active := GwFunctionInput.new()
	root.add_child(active)
	active.size = Vector2(550, 100)
	active.text = "π".repeat(50)
	expect(int(active.call("_font_size")) == GwFunctionEdit.font_size(active.text, active.size.x, active.get_viewport_rect().size.x), "active reconstructed input shares the native sizing function")
	active.queue_free()
	native.queue_free()
	await process_frame
	print("INPUT_SIZE_CHECK %d checks, %d failures" % [checks, failures])
	quit(1 if failures > 0 else 0)
