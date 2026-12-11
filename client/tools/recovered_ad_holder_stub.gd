extends Control
## Desktop stub for `Ad_holder` (`recovered-src/main.tscn` attaches `res://Ad_holder.gd`
## onto `[node name="Ad_holder" type="Control"]`, with child `GraphwarAdSwitch`).
## Original `Ad_holder.gd` depends on 7 proprietary mobile AdMob plugin types that are
## absent on desktop. Original `AdContainer.gd` only needs `signal ad_loaded` and
## `var ad_size: Vector2i`, and `GraphwarRootNode::show_screen` defers
## `create_ad_view` / `destroy_ad_view` onto `Ad_holder`.

signal ad_loaded

var ad_size: Vector2i = Vector2i(0, 0)

func create_ad_view() -> void:
	pass

func destroy_ad_view() -> void:
	pass
