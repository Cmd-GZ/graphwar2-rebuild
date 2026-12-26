#!/usr/bin/env python3
"""Map the named Mac 2.0.60 direct calls for the Linux dispatch experiment."""

import argparse
from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64
from macos_symbols import images
from macos_closures import direct_calls
from linux_oracle import _require as check

KEYPAD = "<graphwarrust::function_button_manager::FunctionButtonManager>::new::{closure#0}"
ROOT = "<graphwarrust::graphwar_root_node::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready::{closure#3}"
BACK = "<graphwarrust::graphwar_backend::GraphwarBackend>::button_pressed"
EDIT = "<graphwarrust::graphwar_function_input::GraphwarFunctionInput>::"
METHODS = (
    "insert_text_at_caret",
    "delete_token_at_caret",
    "delete_token_after_caret",
    "move_caret_left",
    "move_caret_right",
    "move_caret_home",
    "move_caret_end",
    "clear",
)
CLIENT = "<graphwarrust::graphwar_game_client::GraphwarGameClient>::fire_function"
INSERT = "<godot_core::gen::classes::line_edit::re_export::LineEdit>::insert_text_at_caret::<&str>"

BIND = "<godot_core::obj::raw_gd::RawGd<graphwarrust::graphwar_function_input::GraphwarFunctionInput>>::bind_mut"
ORDER = (
    "clear",
    "insert_text_at_caret",
    "delete_token_at_caret",
    "move_caret_left",
    "move_caret_home",
    "delete_token_after_caret",
    "move_caret_right",
    "move_caret_end",
)


def inspect_hold(image, arm):
    method = "<graphwarrust::graphwar_button::GraphwarButton as godot_core::gen::classes::button::re_export::IButton>::process"
    addr = image.one(method)
    cs = Cs(CS_ARCH_ARM64, 0) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    code = {pc: (op, arg) for pc, _, op, arg in cs.disasm_lite(image.span(addr), addr)}
    if arm:
        expected = {
            0xCB368: ("ldr", "w8, [x19, #0x68]"),
            0xCB36C: ("cmn", "w8, #1"),
            0xCB370: ("b.eq", "#0xcb400"),
            0xCB374: ("mov", "w8, #-1"),
            0xCB378: ("str", "w8, [x19, #0x68]"),
        }
    else:
        expected = {
            0xA45BB: ("cmp", "dword ptr [r14 + 0x68], -1"),
            0xA45C0: ("je", "0xa466c"),
            0xA45C6: ("mov", "dword ptr [r14 + 0x68], 0xffffffff"),
        }
    for pc, want in expected.items():
        check(code[pc] == want, (hex(pc), want, code[pc]))
    print(
        image.arch,
        "process, check, conditional clear",
        hex(addr),
        hex(min(expected)),
        hex(max(expected)),
    )


def inspect(image):
    def calls(name):
        return list(direct_calls(image, image.one(name)))

    def selected(name, target):
        return [pc for pc, a in calls(name) if a == image.one(target)]

    arch = image.arch
    arm = arch == "arm64"
    check(arch in ("x86_64", "arm64"), arch)
    inspect_hold(image, arm)
    (root,) = selected(ROOT, BACK)
    (fire,) = selected(BACK, CLIENT)
    print(
        arch,
        "ready #3 -> button_pressed -> fire_function",
        *(hex(p) for p in (root, image.one(BACK), fire, image.one(CLIENT))),
    )
    check((root, fire) == ((0x15E788, 0x148D04) if arm else (0x11AB8C, 0x3086C)))
    names = {image.one(EDIT + m): m for m in METHODS}
    bind = image.one(BIND)
    sequence = [(p, names.get(a, "bind")) for p, a in calls(KEYPAD) if a in names or a == bind]
    check([s for p, s in sequence] == [s for name in ORDER for s in ("bind", name)], (arch, sequence))
    print(arch, "keypad", hex(image.one(KEYPAD)), "bind_mut", hex(bind))
    for i, name in enumerate(ORDER):
        start = sequence[2 * i][0]
        end = sequence[2 * i + 1][0]
        pieces = selected(EDIT + name, EDIT + "substr")
        check(len(pieces) == (4 if name in METHODS[1:5] else 0), (name, pieces))
        print(arch, name, hex(start), hex(end), "substr", *[hex(v) for v in pieces])
    if arm:
        (site,) = selected(EDIT + "insert_text_at_caret", INSERT)
        check((site, image.one(INSERT)) == (0xBC6F0, 0x51464))
        print(arch, hex(site), hex(image.one(INSERT)), INSERT)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    bins = images()
    check(set(bins) == {"x86_64", "arm64"})
    for image in bins.values():
        inspect(image)
