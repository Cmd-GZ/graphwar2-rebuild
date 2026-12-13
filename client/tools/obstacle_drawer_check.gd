extends SceneTree
## 以 GraphwarPlane 的真实 ObstacleDrawer 字段验收障碍掩膜、贴图和刷新矩形。
## 先执行 godot --headless --path client --script res://tools/obstacle_drawer_check.gd
## 再去掉 --headless 复核 ImageTexture::update 后的渲染器读回。
const PLANE := "GraphwarPlane"
const EXTENSION_PATH := "res://gw2rebuild.gdextension"

## 掩膜/图的固定尺寸（`plane::CANVAS_W/H`；原版 `create_from_data` 的立即数 `0x3e8` / `0x258`）。
const CANVAS_W := 1000
const CANVAS_H := 600
## Godot 4 的 `Image::Format::LA8` 枚举值（原版 `mov w3, #0x1`）。
const FORMAT_LA8 := 1
## 1 个游戏单位 = 20 px（`plane::PX_PER_UNIT`）⇒ `radius = 1` 的圆半径 20 px。
const OBSTACLE_PX_RADIUS := 20

var _checks := 0
var _failures: PackedStringArray = []

func ok(cond: bool, what: String) -> void:
	_checks += 1
	if cond:
		print("ok   %s" % what)
	else:
		_failures.append(what)
		print("FAIL %s" % what)

func _method_names(obj: Object) -> PackedStringArray:
	var names := PackedStringArray()
	for m in obj.get_method_list():
		names.append(String(m.name))
	return names

## 引擎侧读贴图像素：`ImageTexture.get_image()` 是 Godot 自己的方法，GDScript 直接调。
## 返回 0..255 的 alpha；拿不到返回 -1。
func _texture_alpha(sprite: Sprite2D, px: int, py: int) -> int:
	if sprite == null or sprite.texture == null:
		return -1
	var img: Image = sprite.texture.get_image()
	if img == null or img.is_empty():
		return -1
	return int(round(img.get_pixel(px, py).a * 255.0))

func _initialize() -> void:
	if not ClassDB.class_exists(PLANE):
		GDExtensionManager.load_extension(EXTENSION_PATH)
	ok(ClassDB.class_exists(PLANE), "已注册 GraphwarPlane")
	ok(not ClassDB.class_exists("ObstacleDrawer"), "ObstacleDrawer 是棋盘内部字段")
	var node := ClassDB.instantiate(PLANE) as Control
	ok(node != null, "实例化独立棋盘")
	if node == null:
		_finish()
		return
	var names := _method_names(node)
	for method in ["update_obstacles", "add_obstacle", "carve_hole", "clear_obstacles",
			"mask_value_at", "occupied_pixels", "obstacle_sprite", "sprite_count",
			"texture_is_null", "image_size", "image_format", "image_instance_id",
			"sprite_position", "sprite_scale", "update_call_count", "texture_update_count",
			"mask_edit_count", "updates_per_frame", "images_per_frame", "texture_alpha_at"]:
		ok(names.has(method), "棋盘探针 %s()" % method)
	ok(not names.has("is_obstacle"), "碰撞判定归障碍管理器")
	_check_lifetime(node)
	node.free()
	await _check_plane()
	_finish()


func _check_lifetime(node: Control) -> void:
	node.size = Vector2(500.0, 300.0)
	var initial_image := int(node.call("image_instance_id"))
	ok(node.get_child_count() == 3, "构造时只有三个控件")
	ok(node.call("texture_is_null") and node.call("obstacle_sprite") == null, "初始无纹理和精灵")
	ok(initial_image != 0 and node.call("image_size") == Vector2i(CANVAS_W, CANVAS_H),
		"初始已创建全画布 Image")
	ok(node.call("image_format") == FORMAT_LA8, "初始 Image 已是 LA8")
	ok(node.call("occupied_pixels") == 0 and node.call("mask_value_at", 500, 300) == 255,
		"初始掩膜为空")
	ok(node.call("mask_value_at", -1, 0) == -1, "越界值为 -1")
	ok(node.call("sprite_count") == 0, "初始零精灵")
	ok(node.call("updates_per_frame") == 0 and node.call("images_per_frame") == 0, "初始无上传")
	var occupied: int = node.call("add_obstacle", 0.0, 0.0, 1.0)
	ok(int(node.call("mask_edit_count")) == 1, "add_obstacle 记了 1 次掩膜编辑")
	ok(occupied > 1200 and occupied < 1400,
		"半径 20 px 的圆面积 ≈ 1257（实际被占 %d 像素）" % occupied)
	ok(int(node.call("mask_value_at", 500, 300)) == 0, "圆心 (500,300) 被填 = 0")
	ok(int(node.call("mask_value_at", 500 - OBSTACLE_PX_RADIUS, 300)) == 0,
		"左边界 x = 480 仍被填（`obstacle_rect` 的 min_x = 480）")
	ok(int(node.call("mask_value_at", 500 - OBSTACLE_PX_RADIUS - 1, 300)) == 255,
		"再左一格 x = 479 已空（硬填行的边界是 480..520）")
	ok(int(node.call("mask_value_at", 500 + OBSTACLE_PX_RADIUS, 300)) == 0, "右边界 x = 520 被填")
	ok(int(node.call("mask_value_at", 500, 300 - OBSTACLE_PX_RADIUS)) == 0, "上边界 y = 280 被填")

	# 原版 0x3ee845 到 0x3eef8e 的首建分支不读取 size，也不读翻转。
	ok(node.call("update_obstacles", true), "镜像条件下首次上传")
	var first_image := int(node.call("image_instance_id"))
	ok(first_image != initial_image, "第一张有数据的 Image 替换初始空图")
	ok(node.get_child_count() == 4, "首建分支只新增一项")
	ok(int(node.call("sprite_count")) == 1, "其中 1 个是 Sprite2D")
	ok(not bool(node.call("texture_is_null")), "贴图非空")
	ok(node.call("image_size") == Vector2i(CANVAS_W, CANVAS_H),
		"Image 尺寸 = (1000, 600)（原版立即数 0x3e8 / 0x258）")
	ok(int(node.call("image_format")) == FORMAT_LA8, "Image 格式 = 1 = LA8")
	var child := node.call("obstacle_sprite") as Sprite2D
	ok(child != null and child.get_parent() == node, "精灵直接挂在棋盘")
	if child == null:
		return
	ok(child.position == Vector2.ZERO and child.scale == Vector2.ONE, "首建分支保留引擎默认位置与缩放")
	ok(String(child.name).begins_with("@Sprite2D@"),
		"子节点是引擎自动名 @Sprite2D@N（实际 %s）" % child.name)
	var sprite := child
	if sprite != null:
		ok(sprite.texture != null, "Sprite2D.texture 非空")
		if sprite.texture != null:
			ok(sprite.texture.get_width() == CANVAS_W and sprite.texture.get_height() == CANVAS_H,
				"贴图尺寸 1000×600（实际 %d×%d）" % [sprite.texture.get_width(), sprite.texture.get_height()])
		# 5) 引擎侧像素：障碍 = 不透明黑、空白 = 全透明
		ok(_texture_alpha(sprite, 500, 300) == 255,
			"贴图圆心 alpha = 255（障碍不透明；实际 %d）" % _texture_alpha(sprite, 500, 300))
		ok(_texture_alpha(sprite, 500 - OBSTACLE_PX_RADIUS, 300) == 255, "贴图左边界 alpha = 255")
		ok(_texture_alpha(sprite, 500 - OBSTACLE_PX_RADIUS - 1, 300) == 0, "贴图 x = 479 alpha = 0")
		ok(_texture_alpha(sprite, 0, 0) == 0, "贴图左上角 alpha = 0（空 = 全透明）")
		var img: Image = sprite.texture.get_image()
		if img != null:
			var center := img.get_pixel(500, 300)
			ok(center.r == 0.0 and center.g == 0.0 and center.b == 0.0,
				"障碍像素是**黑**（L = 0，逐位：0x422cd4 的 sturb wzr）")
		else:
			ok(false, "Texture2D.get_image() 拿不到 Image")

	ok(node.call("texture_update_count") == 1 and node.call("update_call_count") == 1, "首次上传一次")
	var texture := child.texture
	var before := int(node.call("occupied_pixels"))
	node.call("carve_hole", 0.0, 0.0, 0.5)
	ok(node.call("occupied_pixels") < before and node.call("mask_value_at", 500, 300) == 255,
		"挖洞清空圆心")
	ok(node.call("texture_alpha_at", 500, 300) == 255, "再次上传前原有数据不变")
	ok(node.call("update_obstacles", false), "更新挖洞后的贴图")
	ok(node.get_child_count() == 4 and node.call("obstacle_sprite") == child, "复用精灵")
	ok(child.texture == texture, "复用 ImageTexture")
	ok(node.call("image_instance_id") == first_image, "第二次上传的临时 Image 不替换首张图")
	ok(child.position == Vector2(250.0, 150.0) and child.scale == Vector2(0.5, -0.5),
		"第二次刷新开始读棋盘尺寸、设置位置和缩放")
	ok(node.call("texture_alpha_at", 500, 300) == 0, "挖洞后圆心透明")
	ok(node.call("texture_alpha_at", 480, 300) == 255, "挖洞后外缘不透明")
	ok(node.call("texture_alpha_at", 0, 0) == 0, "画布角落仍透明")
	if DisplayServer.get_name() != "headless":
		ok(_texture_alpha(child, 500, 300) == 0, "渲染器回读挖洞后的圆心透明")
	node.size = Vector2(1000.0, 600.0)
	ok(node.call("update_obstacles", true), "第三次刷新")
	ok(child.position == Vector2(500.0, 300.0) and child.scale == Vector2(-1.0, -1.0),
		"尺寸变化和镜像同时生效")
	ok(node.call("image_instance_id") == first_image and child.texture == texture,
		"第三次上传仍保留首张图、原有纹理")
	ok(node.call("texture_update_count") == 3 and node.call("update_call_count") == 3,
		"三个矩形上传三次")
	ok(node.call("images_per_frame") == 1 and node.call("updates_per_frame") == 1,
		"一次显式刷新只进入一个上传分支")
	node.call("add_obstacle", 5.0, 5.0, 2.0)
	ok(node.call("occupied_pixels") > before, "第二处掩膜生效")
	node.call("clear_obstacles")
	ok(node.call("occupied_pixels") == 0, "清空掩膜")
	ok(node.call("mask_edit_count") == 4, "掩膜编辑共四次")
func _check_plane() -> void:
	var plane := ClassDB.instantiate(PLANE) as Control
	ok(plane != null, "GraphwarPlane 能实例化")
	if plane == null:
		return
	var controls := plane.get_children()
	ok(controls.size() == 3 and plane.call("sprite_count") == 0, "入树前只存在控件")
	plane.call("clear_obstacles")
	plane.set_size(Vector2(500.0, 300.0))
	get_root().add_child(plane)
	await process_frame
	await process_frame
	var sprite := plane.call("obstacle_sprite") as Sprite2D
	ok(plane.get_child_count() == 4 and plane.get_child(3) == sprite, "入树初次刷新只新增一个精灵")
	ok(plane.get_children().slice(0, 3) == controls, "三个控件保持不变")
	if sprite != null:
		var before: int = int(plane.call("texture_update_count"))
		ok(before == 1, "ready 的 on_resized 提交一次全画布刷新（实际 %d）" % before)
		for i in range(3):
			await process_frame
		ok(int(plane.call("texture_update_count")) == before, "空队列连续三帧没有额外上传")
		ok(int(plane.call("images_per_frame")) == 0, "空帧不建图")

		# 先同时改动两处掩膜，只给第一处提交矩形。第二处像素必须仍为透明。
		plane.call("add_obstacle", 0.0, 0.0, 1.0)
		plane.call("add_obstacle", 10.0, 0.0, 1.0)
		plane.call("on_obstacle_partial_update", 40, 0.0, 0.0, 1.0)
		await process_frame
		await process_frame
		ok(int(plane.call("texture_alpha_at", 500, 300)) == 255, "矩形内已更新")
		ok(int(plane.call("texture_alpha_at", 700, 300)) == 0, "矩形外未提前更新")
		ok(int(plane.call("mask_value_at", 700, 300)) == 0, "第二处确实已写入掩膜")

		if DisplayServer.get_name() != "headless":
			var first := plane.call("obstacle_sprite") as Sprite2D
			ok(_texture_alpha(first, 500, 300) == 255, "渲染器回读第一处 alpha 255")
			ok(_texture_alpha(first, 700, 300) == 0, "渲染器回读未提交区域 alpha 0")
		plane.call("carve_hole", 0.0, 0.0, 0.5)
		plane.call("on_obstacle_partial_update", 41, 0.0, 0.0, 0.5)
		plane.call("on_obstacle_partial_update", 40, 10.0, 0.0, 1.0)
		plane.set("mirror_x", true)
		await process_frame
		await process_frame
		ok(int(plane.call("texture_alpha_at", 500, 300)) == 0, "挖洞后圆心透明")
		ok(int(plane.call("texture_alpha_at", 700, 300)) == 255, "第二个矩形也已消费")

		if DisplayServer.get_name() != "headless":
			var last := plane.call("obstacle_sprite") as Sprite2D
			ok(_texture_alpha(last, 500, 300) == 0, "渲染器回读挖洞后 alpha 0")
			ok(_texture_alpha(last, 700, 300) == 255, "渲染器回读第二处 alpha 255")
		ok(int(plane.call("texture_update_count")) == before + 3, "两帧共三个矩形只上传三次")
		ok(int(plane.call("obstacle_update_total")) == before + 3, "棋盘与绘制器上传计数一致")
		ok(plane.call("sprite_scale") == Vector2(-0.5, -0.5), "镜像标志传到障碍精灵")
		plane.set("mirror_x", false)

		# 平面尺寸变了 ⇒ 障碍层的 sprite 跟着变（证明 `update` 拿的是平面的 size）
		plane.set_size(Vector2(800.0, 480.0))
		await process_frame
		await process_frame
		ok(plane.call("sprite_scale") == Vector2(0.8, -0.8),
			"平面 800×480 ⇒ 障碍层 scale (0.8, -0.8)（实际 %s）" % str(plane.call("sprite_scale")))
		ok(plane.call("sprite_position") == Vector2(400.0, 240.0),
			"平面 800×480 ⇒ 障碍层 position (400, 240)")

	plane.queue_free()
	await process_frame

func _finish() -> void:
	var passed: int = _checks - _failures.size()
	print("OBSTACLE_DRAWER %d passed, %d failed" % [passed, _failures.size()])
	for f in _failures:
		print("  FAILED: %s" % f)
	quit(1 if _failures.size() > 0 else 0)
