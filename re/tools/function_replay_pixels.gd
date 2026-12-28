extends SceneTree
## Reproduce the axis, border and one trajectory, without the rest of the match.

const VIEWPORT := Vector2i(750, 450)
const SOURCES := ["534", "535"]
var renderer := ""
var samples := 0
var streams: Dictionary
var pictures: Array[PackedByteArray] = []

class Board extends Control:
	var line: Line2D
	var cmds: Array = []
	var center := Vector2.ZERO
	var heads := 0
	var applied := 0
	var ready_to_draw := false

	static func f(x) -> float:
		return PackedInt32Array([int(x)]).to_byte_array().decode_float(0)

	static func vec(row, first) -> Vector2:
		return Vector2(f(row[first]), f(row[first+1]))

	static func col(row, first) -> Color:
		return Color(f(row[first]), f(row[first+1]), f(row[first+2]), f(row[first+3]))

	func _draw():
		if not ready_to_draw:
			return
		ready_to_draw = false
		var last_read := Vector2.ZERO
		heads = 0
		for op in cmds:
			match op[0]:
				"canvas", "transform":
					draw_set_transform(vec(op, 1), f(op[3]), vec(op, 4))
				"rect":
					draw_rect(Rect2(vec(op, 1), vec(op, 3)), col(op, 5), bool(op[9]), f(op[10]), bool(op[11]))
				"line":
					draw_line(vec(op, 1), vec(op, 3), col(op, 5), f(op[9]), bool(op[10]))
				"new":
					assert(line == null)
					line = Line2D.new()
				"rgba":
					line.default_color = col(op, 2)
				"z":
					line.z_index = int(op[2])
				"child":
					add_child(line)
				"position":
					line.position = vec(op, 2)
				"width":
					line.width = f(op[2])
				"scale":
					line.scale = vec(op, 2)
				"joint":
					line.joint_mode = int(op[2])
				"add":
					assert(int(op[1]) == 1)
					line.add_point(vec(op, 2), -1)
				"fade":
					assert(int(op[1]) == 94 and int(op[2]) == 4607182418800017408)
				"count":
					assert(line.get_point_count() == int(op[2]))
				"read":
					last_read = line.get_point_position(int(op[2]))
				"head":
					assert(last_read == vec(op, 1))
					assert(col(op, 5) == line.default_color)
					draw_circle(last_read, f(op[3]), col(op, 5), true, f(op[4]), false)
					if heads == 0:
						center = line.to_global(last_read)
					heads += 1
				_:
					assert(false, "unhandled command " + str(op[0]))
		applied += 1

func _initialize():
	renderer = OS.get_cmdline_user_args()[0]
	samples = int(OS.get_cmdline_user_args()[1])
	streams = JSON.parse_string(FileAccess.get_file_as_string("res://streams.json"))
	call_deferred("drive")

func drive():
	var gfx := RenderingServer
	var view := SubViewport.new()
	view.size = VIEWPORT
	view.world_2d = World2D.new()
	view.msaa_2d = root.msaa_2d
	view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	root.add_child(view)
	print("display=", DisplayServer.get_name(), " driver=", gfx.get_current_rendering_driver_name(),
		" method=", gfx.get_current_rendering_method(), " device=", gfx.get_video_adapter_name(),
		" msaa_2d=", root.msaa_2d, " size=", view.size)
	assert(view.size == VIEWPORT)
	assert(DisplayServer.get_name() == "X11")
	assert(view.msaa_2d == samples)
	match renderer:
		"vulkan":
			assert(gfx.get_current_rendering_driver_name() == "vulkan" and gfx.get_rendering_device() != null)
			assert(gfx.get_current_rendering_method() == "forward_plus")
		"opengl3":
			assert(gfx.get_current_rendering_driver_name() == "opengl3")
			assert(gfx.get_current_rendering_method() == "gl_compatibility")
		_:
			assert(false, "unexpected renderer")
	var tips := []
	for which in SOURCES:
		var board := Board.new()
		board.size = VIEWPORT
		var axis := Board.new()
		axis.size = VIEWPORT
		axis.z_index = -1
		axis.cmds = streams["axis"]
		axis.ready_to_draw = true
		board.add_child(axis)
		view.add_child(board)
		for row in streams[which]:
			board.cmds = row[2]
			board.ready_to_draw = true
			board.queue_redraw()
			await RenderingServer.frame_post_draw
			assert(not board.ready_to_draw and board.heads == 5)
			if int(row[0]) == 82 or (int(row[0]) == 88 and int(row[1]) in [13888888, 13888889]):
				# The child was dirtied during the parent's draw. Wait for that redraw.
				await RenderingServer.frame_post_draw
				print(which, " tick=", int(row[0]), " ns=", int(row[1]),
					" count=", board.line.get_point_count(), " first center=", board.center)
				if int(row[0]) == 88:
					tips.append(board.center)
				var im := view.get_texture().get_image()
				assert(im != null and im.get_size() == VIEWPORT)
				im.convert(Image.FORMAT_RGBA8)
				pictures.append(im.get_data())
		assert(axis.applied == 1 and board.applied == 21 and board.line.get_point_count() == int(which))
		board.queue_free()
		await RenderingServer.frame_post_draw
	assert(tips.size() == 4 and tips[0] == tips[1] and tips[1] == tips[2])
	assert(tips[3] - tips[2] == Vector2(-0.140625, 0.0))
	assert(pictures.size() == 6)
	for i in range(6):
		var handle := FileAccess.open("res://" + renderer + "-" + str(i) + ".rgba", FileAccess.WRITE)
		assert(handle != null)
		handle.store_buffer(pictures[i])
		handle.close()
	print("CHECK six buffers")
	quit(0)
