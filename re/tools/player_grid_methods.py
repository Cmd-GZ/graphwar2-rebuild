"""Recognize exact production grid symbols on both sides of the host change."""

import re

SCREEN = "gw2_rebuild::graphwar_player_screen_control"
OWNER = f"<{SCREEN}::GraphwarPlayerScreenControl>::"
HOST = f"{SCREEN}::live::GodotPlayerScreenHost"
CONTROL = (
    "godot_core::obj::gd::Gd<godot_core::gen::classes::control::re_export::Control>"
)
VBOX = "godot_core::obj::gd::Gd<godot_core::gen::classes::v_box_container::re_export::VBoxContainer>"
INSERT = "insert_button_in_vbox"
GRID_CALLBACKS = {"load_skins", "load_faces", "load_hats"}
HOST_METHODS = GRID_CALLBACKS | {
    "lock",
    "unlock",
    "pending",
    "load_items",
    "update_buttons_background",
    "update_buttons_background_in_vbox",
}
LLVM = re.compile(r"(?:\.llvm\.\d+| \(\.llvm\.\d+\))\Z")


def matches(name, method, closure=False):
    """Accept a decoded name, without the nm address or symbol kind.

    Callers still check cardinality and direct call sites where required.
    """
    if method not in HOST_METHODS and method != INSERT:
        return False
    if closure and method not in GRID_CALLBACKS:
        return False
    if not name.startswith(OWNER):
        return False
    name = LLVM.sub("", name)
    prefix = OWNER + method
    suffix = "::{closure#0}" if closure else ""
    args = f"{CONTROL}, {VBOX}" if method == INSERT else HOST
    return name in (prefix + suffix, f"{prefix}::<{args}>{suffix}")


def connect(name, method):
    """Match the host trait call with this grid loader as its closure."""
    if method not in GRID_CALLBACKS:
        return False
    prefix = f"<{HOST} as {SCREEN}::PlayerScreenHost>::connect::<{OWNER}{method}"
    tail = "::{closure#0}>"
    return LLVM.sub("", name) in (prefix + tail, f"{prefix}<{HOST}>{tail}")
