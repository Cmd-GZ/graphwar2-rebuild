#!/usr/bin/env python3
"""Check two bounded replay exports after disconnect on Linux x86-64.

--check runs the original and, with --client DIR, compares a release build.
--symbols-only performs offline inspection without importing the live probes.
Use a private loopback-only namespace and a new empty executable tmpfs.
Use the video player build with symbols. See the verification guide for the invocation.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile

from godot_pair import FILES, GAME, GODOT, MOUSE_CLICK
from self_audit_live import find_free_display_num

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True

SAMPLE = ROOT / ".reference/replays/gw2-replays-snapshot/replays/1784121825"
DIGEST = "74456aaeda38be188e7891dc58b3ab4adbb75e15ad7a8b7556fafc665dc7a958"
LIB = "libgw2_rebuild.so"
NATIVE = {
    "lib": "libgraphwarrust.so",
    "sites": dict(
        frame=0x3A5760,
        open=0x514F20,
        played=0x3D7380,
        button=0x3B0830,
        step=0x3D68B0,
        create=0x4F0BB0,
        disable=0x3D9E40,
        enable=0x3D9B50,
        query=0x515140,
        add=0x4F0E20,
        save=0x4F0610,
        mute=0x89D7A0,
    ),
    "fields": dict(
        mode=0x1704, prev=0x1705, writer=0xC8, target=0x16FC, tick=88, cursor=8,
        audio=0x16F0, hidden=0xE9, absent="0x8000000000000000",
    ),
}

# SceneTree.process_frame resumes *before* this iteration's root node process.
# A queued press takes one iteration. The first capture is in the next one.
SCENE = r"""extends SceneTree
var main: Node
var clip
var forward
var budget := -1
var report := {}

func _initialize():
    process_frame.connect(limit)
    call_deferred("run")

func limit():
    if budget > 0:
        budget -= 1
        if budget == 0:
            main.set_process(false)

func stop(code: int):
    if main:
        main.set_process(false)
    print("CLIP_PROBE ", JSON.stringify(report))
    quit(code)

func find_button(key):
    var matches = []
    for node in main.find_children("*", "GraphwarButton", true, false):
        if node.input_text == key:
            matches.append(node)
    return matches[0] if matches.size() == 1 else null

func status():
    return {"play":main.find_child("PlayScreen", true, false).is_visible_in_tree(),
        "popup":main.find_child("DisconnectedPopUp", true, false).is_visible_in_tree(),
        "save":clip.is_visible_in_tree(), "disabled":clip.disabled,
        "mute":AudioServer.is_bus_mute(0)}

""" + MOUSE_CLICK + r"""func run():
    var home = OS.get_environment("HOME")
    if not ProjectSettings.globalize_path("user://").begins_with(home + "/"):
        stop(5)
        return
    if OS.get_system_dir(OS.SYSTEM_DIR_PICTURES) != home + "/Pictures":
        stop(6)
        return
    DirAccess.make_dir_recursive_absolute("user://replays")
    if DirAccess.copy_absolute(OS.get_environment("GW2_REPLAY"), "user://replays/1784121825") != OK:
        stop(7)
        return
    root.size = Vector2i(768, 464)
    root.content_scale_size = root.size
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    for i in 8: await process_frame
    # Set up the menu and replay row only. Never emit a navigation or clip signal.
    find_button("replay").emit_signal("pressed")
    var box = main.find_child("ReplaysContainer", true, false)
    for i in 120:
        if box.get_child_count() > 0: break
        await process_frame
    if box.get_child_count() != 1:
        stop(8)
        return
    for i in 3: await process_frame
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    for i in 200:
        if FileAccess.file_exists(go): break
        await process_frame
    if not FileAccess.file_exists(go):
        stop(9)
        return
    box.get_child(0).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    for i in 5: await process_frame
    clip = find_button("save_clip")
    forward = find_button("⏭")
    if not clip or not forward:
        stop(10)
        return
    report.first = mouse(forward)
    for i in 4: await process_frame
    if report.first.pressed != 1:
        stop(11)
        return
    if OS.get_environment("GW2_PRIOR") == "1":
        budget = 42
        report.prior = mouse(clip)
        for i in 42: await process_frame
        report.restored = status()
        if report.prior.pressed != 1 or not report.restored.save or not forward.is_visible_in_tree():
            stop(12)
            return
        main.set_process(true)
    report.second = mouse(forward)
    for i in 4: await process_frame
    if report.second.pressed != 1:
        stop(13)
        return
    report.before = status()
    var viewport = root.get_visible_rect().size
    report.viewport = [viewport.x, viewport.y]
    budget = 3
    report.click = mouse(clip)
    report.after = []
    for i in 3:
        await process_frame
        report.after.append(status())
    # Re-enable the root only for a bounded exit test.
    main.set_process(false)
    report.recovery = []
    var quit_button = find_button("ask_exit_play")
    if quit_button:
        report.exit = mouse(quit_button)
        budget = 3
        main.set_process(true)
        for i in 3:
            await process_frame
            report.recovery.append(status())
        main.set_process(false)
    for i in 3: await process_frame
    stop(0)
"""


# The two Option slots live in the same backend for this entire scene.
# Take both addresses from the actual checkpoint call, then verify that
# each subsequent replay invocation uses these slots before inspecting them.
TRACE = r"""
const base = Process.getModuleByName(lib).base;
let root = null, f, active = false, n = 0, none = null;
let player = null, client = null;
function hook(key, body) { Interceptor.attach(base.add(sites[key]), body); }
function checkSlots(args) {
    if (!player) {
        player = ptr(args[0].toString());
        client = ptr(args[1].toString());
    }
    if (!player.equals(args[0]) || !client.equals(args[1]))
        throw new Error("replay or client moved");
}
function state() {
    const prev = root.add(fields.prev).readU8();
    return {mode:root.add(fields.mode).readU8(), prev:prev === none ? null : prev,
            client:!client.readPointer().isNull(), player:player.readU32() !== 2,
            target:root.add(fields.target).readU32(),
            writer:!root.add(fields.writer).readPointer().equals(ptr(fields.absent))};
}
hook("frame", {
    onEnter(args) {
        root = ptr(args[0].toString());
        f = {calls:[], commands:[], played:null, muteSites:[], mutes:[]};
    },
    onLeave() {
        if (active && ++n <= 96) {
            f.end = state();
            send(f);
        }
        root = null;
    }
});
hook("open", {onEnter() {
    if (root) {
        active = true;
        none = root.add(fields.prev).readU8();
        f.none = none;
        f.calls.push("open");
    }
}});
hook("step", {onEnter(args) {
    if (root && active) { checkSlots(args); f.calls.push("step"); }
}});
hook("played", {
    onEnter(args) {
        if (root && active) { checkSlots(args); this.observe = true; }
    },
    onLeave() {
        if (this.observe) {
            if (f.played !== null) throw new Error("duplicate replay process");
            f.played = [player.add(fields.tick).readU32(), player.add(fields.cursor).readU64().toNumber()];
        }
    }
});
hook("button", {onEnter(args) {
    if (!root || !active) return;
    const len = args[2].toUInt32();
    const key = (len === 3 || len === 9 || len === 13) ? args[1].readUtf8String(len) : "";
    f.commands.push(key === "save_clip" ? "clip" : key === "⏭" ? "next" : key === "ask_exit_play" ? "exit" : "other");
    f.before = state();
}});
for (const k of ["create", "disable", "enable", "add", "save"]) {
    hook(k, {onEnter() { if (root && active) f.calls.push(k); }});
}
// The exit path can inline the hidden flag assignment without calling
// the button host wrapper. Observe the common engine call after the store.
hook("mute", {onEnter(args) {
    if (!root || !active) return;
    const rc = root.add(fields.audio).readPointer();
    if (rc.isNull()) throw new Error("missing audio controller");
    const user = rc.add(fields.hidden-1).readU8();
    const hidden = rc.add(fields.hidden).readU8();
    const bus = args[1].toInt32();
    const effective = args[2].toUInt32() & 255;
    f.muteSites.push(this.returnAddress.sub(base).toString());
    f.mutes.push([user, hidden, bus, effective]);
    f.calls.push("hidden"+hidden);
}});
hook("query", {onEnter() {
    if (!root || !active) return;
    // The release build inlines the checkpoint search. Its clip-target
    // clock lookup remains distinguishable from the earlier pause lookup.
    if (queryReturns && !queryReturns.some(pc => this.returnAddress.equals(base.add(pc)))) return;
    f.calls.push("query");
}});
"""


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def only(items, what):
    unique = set(items)
    require(len(unique) == 1, f"{what}: expected one match, got {len(unique)}")
    return unique.pop()


def disassemble(library, symbol):
    start, size = symbol
    dump = subprocess.check_output(
        [
            "objdump",
            "-d",
            "-M",
            "intel",
            "--no-show-raw-insn",
            f"--start-address={start}",
            f"--stop-address={start + size}",
            library,
        ],
        text=True,
        timeout=10,
    )
    rows = []
    for line in dump.splitlines():
        match = re.match(r"^\s*([0-9a-f]+):\s+(.+)", line)
        if match:
            rows.append((int(match[1], 16), " ".join(match[2].split())))
    require(rows and rows[0][0] == start, "missing disassembly at symbol entry")
    return rows


def snapshot_fields(body, start, mode):
    """Older builds copy control state before decoding the command."""
    prefix = body[: next(i for i, ins in enumerate(body) if ins.startswith("call "))]
    reads = []
    for ins in prefix:
        m = re.match(r"mov(?:zx)? \w+,(BYTE|DWORD|WORD) PTR \[(r\w+)\+(0x\w+)\]", ins)
        if m and m[2] not in ("rsp", "rip"):
            reads.append((m[1], int(m[3], 16)))
    require(
        ("BYTE", mode) in reads and ("BYTE", mode + 1) in reads,
        "expected paired app_mode and previous_game_state byte reads",
    )
    prev = mode + 1
    cmp_re = r"cmp QWORD PTR \[\w+\+(0x\w+)\],(0x[0-9a-f]+)"
    writer, absent = only(
        ((int(m[1], 16), m[2]) for ins in prefix if (m := re.fullmatch(cmp_re, ins))),
        "writer presence check",
    )
    require(
        any(re.match(rf"lea rdi,\[\w+\+{writer:#x}\]", ins) for _, ins in start),
        "on_start_video does not address the writer slot",
    )
    # The control-state snapshot reads one u32 before the mode byte.
    target = only(
        (disp for kind, disp in reads[: reads.index(("BYTE", mode))] if kind == "DWORD"), "video_end_tick"
    )
    require(
        any(re.match(rf"mov DWORD PTR \[\w+\+{target:#x}\],\w+", ins) for ins in body),
        "no matching video_end_tick store",
    )
    return dict(mode=mode, prev=prev, writer=writer, absent=absent, target=target)


def root_register(rows, arg="rdi"):
    """Find the saved root receiver before the first call."""
    copies = []
    for _, ins in rows:
        if ins.startswith("call "):
            break
        if m := re.fullmatch(rf"mov (r\w+),{arg}", ins):
            copies.append(m[1])
    return only(copies, "root receiver")


def video_receiver(rows):
    """A returned image occupies a tag and two words, before self in the ABI."""
    out = root_register(rows)
    body = [ins for _, ins in rows]
    present = f"mov QWORD PTR [{out}],0x1"
    if present not in body:
        return out  # Older bool-returning helper.
    i = only((j for j, ins in enumerate(body) if ins == present), "image tag")
    parts = body[max(0, i - 3):i]
    words = all(
        any(re.fullmatch(rf"mov QWORD PTR \[{out}\+{offset:#x}\],r\w+", ins) for ins in parts)
        for offset in (8, 16)
    )
    # Other builds copy the two words from the stack with one vector move.
    packed = i >= 2 and re.fullmatch(r"movups (xmm\d+),XMMWORD PTR \[rsp\+0x\w+\]", body[i - 2])
    require(
        f"mov QWORD PTR [{out}],0x0" in body
        and body[i + 1:i + 2] == [f"mov rax,{out}"]
        and (words or (packed and body[i - 1] == f"movups XMMWORD PTR [{out}+0x8],{packed[1]}")),
        "incomplete viewport image return",
    )
    return root_register(rows, "rsi")


def switch_edges(frame, library):
    """Read the two signed, table-relative dispatches in this optimized process."""
    edges = {}
    sizes = [8, 5]  # GraphwarGameState, AppMode
    for j, (_, ins) in enumerate(frame):
        if not re.fullmatch(r"jmp r\w+", ins):
            continue
        require(j >= 3 and sizes, "unexpected process dispatch")
        reg = ins.split()[1]
        setup, index, add = [v for _, v in frame[j-3:j]]
        base = re.fullmatch(r"lea (r\w+),\[rip\+0x\w+\] # ([0-9a-f]+) .*", setup)
        require(
            base and add == f"add {reg},{base[1]}"
            and index == f"movsxd {reg},DWORD PTR [{base[1]}+{reg}*4]",
            "unknown process dispatch",
        )
        addr, count = int(base[2], 16), sizes.pop(0)
        data = subprocess.check_output(
            ["objdump", "-s", "-j", ".rodata", f"--start-address={addr}",
             f"--stop-address={addr + 4 * count}", library],
            text=True, timeout=10,
        )
        targets = []
        for line in data.splitlines():
            cols = line.split()
            if not cols or not re.fullmatch("[a-f0-9]+", cols[0]):
                continue
            require(int(cols[0], 16) == addr + len(targets) * 4, "dispatch table address")
            for word in cols[1:1 + min(count - len(targets), 4)]:
                require(re.fullmatch("[a-f0-9]{8}", word), "incomplete dispatch entry")
                targets.append(addr + int.from_bytes(bytes.fromhex(word), "little", signed=True))
        require(len(targets) == count, "truncated dispatch table")
        edges[j] = targets
    require(not sizes, "missing process dispatch")
    return edges


def current_tick_slot(library):
    """Resolve the borrowed frame clock without assuming a particular link order."""
    dump = subprocess.check_output(["objdump", "-CtR", library], text=True, timeout=20)
    symbol = r"^([0-9a-f]+) +[lg] +F \.text\s+\w+ +<\S+::VideoFrame as \S+::RecordingFrame>::current_tick$"
    pc = only(re.findall(symbol, dump, re.M), "recording clock")
    slot = rf"^([0-9a-f]+) R_X86_64_RELATIVE +\*ABS\*\+0x{pc}$"
    return int(only(re.findall(slot, dump, re.M), "recording clock slot"), 16)


def late_receivers(frame, loads, edges, mode, writer, absent, *, saved_root=None, inline_target=None,
                   direct_clock=None):
    """Prove each receiver comes from the original root on every inbound path."""
    body = [ins for _, ins in frame]
    indexes = {pc: j for j, (pc, _) in enumerate(frame)}
    parents = [[] for _ in frame]
    for j, ins in enumerate(body):
        if j + 1 < len(body) and not re.match(r"(?:jmp|ret|ud2)\b", ins):
            parents[j+1].append(j)
        if ins.startswith("j"):
            match = re.match(r"j\w+ ([0-9a-f]+)\b", ins)
            targets = [int(match[1], 16)] if match else edges.get(j)
            require(targets, "unknown process branch")
            for pc in targets:
                require(pc in indexes, "process branch outside body")
                parents[indexes[pc]].append(j)

    # A caller-saved register may only cross a call after a fresh reload.
    names = {"rbx": ("rbx", "ebx", "bx", "bl", "bh"), "rdx": ("rdx", "edx", "dx", "dl", "dh")}
    if saved_root is not None or direct_clock is not None:
        names["r13"] = ("r13", "r13d", "r13w", "r13b")
    direct_root = direct_clock is not None and saved_root is None
    saved_reg = loads[saved_root[0]] if saved_root else None
    split = saved_reg == "rbp" and direct_clock is not None
    if split:
        names.update(rbp=("rbp", "ebp", "bp", "bpl"), rax=("rax", "eax", "ax", "al", "ah"))
    if split or direct_root:
        names.update(r14=("r14", "r14d", "r14w", "r14b"), r15=("r15", "r15d", "r15w", "r15b"))
    proven = set()

    def prove(j, reg, visiting, offset=0):
        key = j, reg, offset
        if key in proven:
            return
        if direct_root and reg == "rbx":
            require(not offset and j in intact, "clobbered or unreachable process root")
            return
        require(reg in names and parents[j] and key not in visiting, "unresolved process receiver")
        for p in parents[j]:
            op = body[p].split(" ", 1)[0]
            if loads.get(p) == reg:
                require(not offset, "target comparison lacks field offset")
                continue
            if split and offset and reg in ("r14", "r15") and body[p] == f"lea {reg},[rax+{offset:#x}]":
                prove(p, "rax", visiting | {key})
                continue
            if split and not offset and reg in ("rax", "rbx") and body[p] == f"mov {reg},rbp":
                prove(p, "rbp", visiting | {key})
                continue
            if (direct_root and offset and reg in ("r13", "r14", "r15")
                    and body[p] == f"lea {reg},[rbx+{offset:#x}]"):
                prove(p, "rbx", visiting | {key})
                continue
            if offset and body[p] == f"add {reg},{offset:#x}":
                prove(p, reg, visiting | {key})
                continue
            if (saved_root and reg == saved_reg and (p, reg, 0) in visiting
                    and saved_root[0] < j < p < saved_root[1] and op == "jb"):
                # This is the signal loop before the spill. Its body has
                # already been checked backwards. Require the fallthrough
                # from the prologue too, so the cycle cannot prove itself.
                require(j - 1 in parents[j] and p == j + 6 and body[j:p - 2] == [
                    "xor eax,eax", "bt rbx,r14", "setb al", "mov edi,DWORD PTR [r15+rax*4]",
                ] and body[p - 2].startswith("call ") and body[p - 1] == "add r14d,0xffffffff",
                        "unexpected root loop")
                continue
            if m := re.fullmatch(rf"mov {reg},(rbx|rdx|r13)", body[p]):
                prove(p, m[1], visiting | {key}, offset)
                continue
            if reg in ("r13", saved_reg) and re.fullmatch(r"xchg QWORD PTR \[rip\+0x[0-9a-f]+\],rbx # .+", body[p]):
                # The pending-signal exchange changes RBX and memory, not the root.
                prove(p, reg, visiting | {key}, offset)
                continue
            require(
                (reg in ("rbx", "r13", "rbp", "r14", "r15") or op != "call")
                and op not in ("mul", "div", "idiv", "cdq", "cqo", "leave", "xchg", "push", "pop")
                and not re.match(r"(?:add|sub|mov|lea) rsp,", body[p])
                and (op in ("test", "cmp") or not re.match(
                    rf"\w+ (?:{'|'.join(names[reg])})(?:,|$)", body[p]
                )),
                f"clobbered {reg} before field read at {frame[j][0]:#x}",
            )
            prove(p, reg, visiting | {key}, offset)
        proven.add(key)

    if saved_root is not None or direct_clock is not None:
        children = [[] for _ in frame]
        for j, incoming in enumerate(parents):
            for source in incoming:
                children[source].append(j)

        def reachable(skip=None, seeds=(0,)):
            todo, seen = set(seeds), set()
            while todo:
                j = todo.pop()
                if j == skip:
                    continue
                seen.add(j)
                todo.update(set(children[j]) - seen)
            return seen

        live = reachable()
        parents = [[p for p in incoming if p in live] for incoming in parents]

    if direct_root:
        # The root stays in callee-saved RBX across loops and dispatch tables.
        # Any path through its restore, a subregister write or an unknown
        # register use invalidates it. Reads of [rbx+offset] do not.
        entry, = loads
        require(parents[entry] == [entry - 1], "re-entered root assignment")
        unsafe = set()
        for j in live:
            if j <= entry:
                continue
            op = body[j].split(" # ")[0].replace("[rbx+", "[")
            alias = re.search(r"\b(?:rbx|ebx|bx|bh|bl)\b", op)
            if op.startswith("cpuid") or (alias and op not in ("mov rdi,rbx", "mov rsi,rbx")):
                unsafe.add(j)
        intact = live - reachable(entry) - reachable(seeds=unsafe)

    if saved_root is not None:
        # Ignore unreachable alignment padding, but require each reload
        # to be reachable from entry and dominated by the single spill.
        entry, save, slot_offset = saved_root
        require(not parents[0] and all(parents[j] == [j - 1] for j in range(1, entry + 1)),
                "re-entered root assignment")
        require((set(loads) | {save}) <= live, "unreachable root spill or reload")
        require(not (set(loads) - {entry}) & reachable(save), "uninitialized root spill")
        # Outgoing call arguments can change rsp between the spill and
        # later reloads. Track all paths that lead to a use of this slot.
        used, todo = set(), list(loads)
        while todo:
            j = todo.pop()
            if j not in used:
                used.add(j)
                if j != entry:
                    todo.extend(parents[j])
        depth, todo = {entry: 0}, [entry]
        while todo:
            j = todo.pop()
            ins, d = body[j], depth[j]
            if j == save or j in loads:
                require(d == 0, "shifted root slot")
            elif ins.startswith("push "):
                d += 8
            elif ins == "add rsp,0x20":
                require(d == 32, "unbalanced process call")
                d = 0
            else:
                require(not re.match(r"(?:pop|leave|enter)\b|\w+ (?:rsp|esp|sp|spl)\b", ins),
                        "unexpected stack change")
                if "[rsp" in ins:
                    loc = re.search(r"(?:(\w+) PTR )?\[rsp(?:\+(0x[0-9a-f]+))?\]", ins)
                    require(loc, "indexed stack access")
                    pos = int(loc[2] or "0", 16) - d
                    width = {"BYTE": 1, "WORD": 2, "DWORD": 4, "QWORD": 8, "XMMWORD": 16}
                    n = 1 if ins.startswith("lea ") else width.get(loc[1])
                    require(n and (pos + n <= slot_offset or pos >= slot_offset + 8),
                            "overlapping root slot access")
            for target in children[j]:
                if target in used:
                    if target in depth:
                        require(depth[target] == d, "inconsistent stack depth")
                    else:
                        depth[target] = d
                        todo.append(target)
        require(used == set(depth), "untraced root slot")
        prove(save, saved_reg, set())

    def field(pattern):
        pairs = [(j, m[1]) for j, ins in enumerate(body) if (m := re.fullmatch(pattern, ins))]
        for j, reg in pairs:
            prove(j, reg, set())
        return only((reg for _, reg in pairs), "process field base")

    prev = mode + 1
    state = field(rf"movzx \w+,BYTE PTR \[(r\w+)\+{prev:#x}\]")
    require(field(rf"cmp BYTE PTR \[(r\w+)\+{prev:#x}\],0x6") == state, "state receiver")
    require(field(rf"movzx \w+,BYTE PTR \[(r\w+)\+{mode:#x}\]") == state, "mode receiver")
    empty = field(rf"cmp BYTE PTR \[(r\w+)\+{prev:#x}\],0xff")
    replay = field(rf"cmp BYTE PTR \[(r\w+)\+{mode:#x}\],0x4")
    if inline_target is not None:
        # Summary and clip each compare the current tick via a borrowed
        # end-tick pointer. Trace both pointers back to the root receiver.
        owner = "rbx" if direct_root else saved_reg
        checks = [j for j, op in enumerate(body) if op == f"cmp QWORD PTR [{owner}+{writer:#x}],{absent}"]
        # RBP with a spill uses distinct pointers. With the root in RBX
        # rustc can reuse R13 or dedicate R15 and R14 to the two arms.
        reuse = ("r13", "r13")
        separate = ("r15", "r14")
        shape = {"cmp eax,DWORD PTR [r13+0x0]": "r13"}
        if split or direct_root:
            shape.update({f"cmp eax,DWORD PTR [{r}]": r for r in separate})
        clocks = [j for j, op in enumerate(body) if op in shape]
        require(len(checks) == len(clocks) == 2 and checks[0] < clocks[0] < checks[1] < clocks[1],
                "expected two recording arms in process")
        ticks = tuple(shape[body[c]] for c in clocks)
        if direct_root:
            require(ticks in (reuse, separate), "wrong end-tick arm")
            prologue = body[:entry - 1]
            require(all(f"push {reg}" in prologue for reg in ticks), "unsaved end-tick pointer")
        else:
            require(ticks == (separate if split else reuse), "wrong end-tick arm")
        for check, clock, tick in zip(checks, clocks, ticks, strict=True):
            require(body[check + 1].startswith("je ") and body[clock - 1].startswith("call ")
                    and clock + 1 < len(body) and body[clock + 1].startswith("jae "),
                    "unexpected recording guard")
            if direct_clock is not None:
                pointer = (f"lea {tick},[rbx+{inline_target:#x}]" if direct_root
                           else f"add r13,{inline_target:#x}")
                if split:
                    pointer = f"lea {tick},[rax+{inline_target:#x}]"
                target = only((j for j in range(check, clock) if body[j] == pointer), "end-tick pointer")
                call = re.fullmatch(rf"call QWORD PTR \[rip\+(0x[0-9a-f]+)\] # {direct_clock:x}(?: .*)?",
                                    body[clock - 1])
                receivers = ("rbx", "rbp", "rax") if split else (owner,) * 3
                require((state, empty, replay) == receivers and parents[check + 1] == [check]
                        and any(j > clock + 1 for j in children[check + 1]),
                        "recording guard does not bypass capture")
                require(call and frame[clock][0] + int(call[1], 16) == direct_clock
                        and clock in live and clock not in reachable(check) and clock not in reachable(target)
                        and parents[clock] == [clock - 1] and parents[clock + 1] == [clock],
                        "unproven recording clock")
            prove(check, owner, set())
            prove(clock, tick, set(), inline_target)
        return state, empty, replay, owner
    load = rf"mov (r\w+),QWORD PTR \[(r\w+)\+{writer:#x}\]"
    j, owner = only(
        ((j, m[2]) for j, ins in enumerate(body[:-1])
         if (m := re.fullmatch(load, ins)) and body[j+1] == f"cmp {m[1]},{absent}"),
        "writer presence test",
    )
    prove(j, owner, set())
    return state, empty, replay, owner


def process_receivers(frame, mode, library=None, writer=None, absent=None, inline_target=None):
    """Resolve state, empty tag, Replay and writer reads of the same receiver."""
    body = [ins for _, ins in frame]
    i = 0
    while i < len(body) and body[i].startswith("push "):
        i += 1
    spill = r"mov QWORD PTR \[rsp\+(0x[0-9a-f]+)\],rdi"
    size = re.fullmatch(r"sub rsp,(0x[0-9a-f]+)", body[i]) if i < len(body) else None
    if not size or i + 1 >= len(body) or not (saved := re.fullmatch(spill, body[i + 1])):
        reg = root_register(frame)
        if inline_target is not None and reg == "rbx" and library is not None:
            require(size and body[i + 1] == "mov rbx,rdi" and "push rbx" in body[:i]
                    and "push r13" in body[:i], "unsaved recording receiver")
            return late_receivers(frame, {i + 1: reg}, switch_edges(frame, library), mode, writer, absent,
                                  inline_target=inline_target, direct_clock=current_tick_slot(library))
        split = reg == "rbp" and inline_target is not None and library is not None
        if split:
            require(all(f"push {r}" in body[:i] for r in ("rbp", "r14", "r15", "rbx")),
                    "unsaved recording receiver")
        require(inline_target is None or split or (reg == "r13" and library is not None),
                "unknown inline recording receiver")
        if not split and (reg != "r13" or library is None):
            return (reg,) * 4
        require(size and int(size[1], 16) >= 16 and body[i + 1] == f"mov {reg},rdi",
                "expected root in saved register")
        # A borrowed VideoFrame extends the lifetime of the root spill
        # past several temporary slots. In some inlined builds R13 itself
        # reloads the root after each borrow and keeps it for state reads.
        reader = only((m[1] for ins in body
                       if (m := re.fullmatch(rf"movzx \w+,BYTE PTR \[(r\w+)\+{mode + 1:#x}\]", ins))),
                      "state reader")
        reused = reader == "r13" and inline_target is not None and "push r13" in body[:i]
        require(reader == "rbx" or reused, "unknown spilled state receiver")
        offset = only(
            (int(m[1], 16) for ins in body
             if (m := re.fullmatch(rf"mov QWORD PTR \[rsp\+(0x[0-9a-f]+)\],{reg}", ins))
             and f"mov {reader},QWORD PTR [rsp+{m[1]}]" in body),
            "root spill shared with state reader",
        )
        require(offset % 8 == 0 and offset + 8 <= int(size[1], 16), "invalid root spill")
        slot = f"[rsp+{offset:#x}]"
        save = only((j for j, op in enumerate(body) if op == f"mov QWORD PTR {slot},{reg}"),
                    "root spill from r13")
        loads = {i + 1: reg}
        for j, ins in enumerate(body):
            if slot in ins and j != save:
                copy = re.fullmatch(rf"mov (r\w+),QWORD PTR {re.escape(slot)}", ins)
                require(copy and j > save, "unexpected root slot access")
                loads[j] = copy[1]
        require(any(j > save and reg == reader for j, reg in loads.items()), "missing state reload")
        require(not reused or set(loads.values()) == {reader}, "mixed state reloads")
        return late_receivers(frame, loads, switch_edges(frame, library), mode, writer, absent,
                              saved_root=(i + 1, save, offset), inline_target=inline_target,
                              direct_clock=current_tick_slot(library) if reused or split else None)

    require(inline_target is None, "unknown inline root spill")
    offset = int(saved[1], 16)
    require(offset % 8 == 0 and offset + 8 <= int(size[1], 16), "invalid root spill")
    slot = f"[rsp+{saved[1]}]"
    first_call = next((j for j, ins in enumerate(body) if ins.startswith("call ")), 0)
    loads = {}
    for j, ins in enumerate(body[i + 2:], i + 2):
        if j < first_call:
            require(not re.fullmatch(rf"mov r\w+,rdi|{spill}", ins), "ambiguous root save")
        if slot in ins:
            m = re.fullmatch(rf"mov (r\w+),QWORD PTR {re.escape(slot)}", ins)
            require(m and j + 1 < len(body), "unexpected root spill use")
            loads[j] = m[1]

    if library is not None and loads and min(loads) > first_call > 0:
        return late_receivers(frame, loads, switch_edges(frame, library), mode, writer, absent)

    # The saved writer base survives calls. The state and Replay arms
    # reload before reading, and the empty arm rejoins via a register copy.
    writer = only((reg for j, reg in loads.items() if j < first_call), "process writer receiver")
    prev = f"{mode + 1:#x}"
    state = only(
        (reg for j, reg in loads.items() if re.fullmatch(rf"movzx \w+,BYTE PTR \[{reg}\+{prev}\]", body[j + 1])),
        "process state receiver",
    )
    replay = only(
        (reg for j, reg in loads.items() if body[j + 1] == f"cmp BYTE PTR [{reg}+{mode:#x}],0x4"),
        "process Replay receiver",
    )
    tag = only(
        (m[1] for ins, copy in zip(body, body[1:])
         if (m := re.fullmatch(rf"cmp BYTE PTR \[(r\w+)\+{prev}\],0xff", ins)) and copy == f"mov {state},{m[1]}"),
        "process empty state receiver",
    )
    require(
        tag in loads.values() and all(f"push {r}" in body[:i] for r in (state, tag, writer)),
        "unsaved process receiver",
    )
    for j, ins in enumerate(body):
        if re.fullmatch(rf"mov ({state}|{tag}),QWORD PTR \[rsp(?:\+0x\w+)?\]", ins):
            require(j in loads, "conflicting process state reload")
    return state, tag, replay, writer


def direct_fields(mode, frame, start, scope, capture, library=None):
    """The direct host reads state in process and writes the target in on_video_target."""
    # The clip and summary arms write the same tick. Capture compares it
    # against the current tick. Failure clears the writer in the same host.
    host = root_register(scope)
    store = rf"mov DWORD PTR \[{host}\+(0x\w+)\],(?!0x)\w+"
    stores = [int(m[1], 16) for _, ins in scope if (m := re.fullmatch(store, ins))]
    target = only(stores, "video_end_tick")
    require(len(stores) == 2, "expected two video_end_tick stores")
    if capture is not None:
        reader = root_register(capture)
        require(any(ins == f"cmp eax,DWORD PTR [{reader}+{target:#x}]" for _, ins in capture),
                "missing capture comparison")
    reset = rf"mov QWORD PTR \[{host}\+(0x\w+)\],(0x[0-9a-f]+)"
    writer, absent = only(
        ((int(m[1], 16), m[2]) for _, ins in scope if (m := re.fullmatch(reset, ins))), "writer reset"
    )
    root, empty, replay, owner = process_receivers(
        frame, mode, library, writer, absent, target if capture is None else None,
    )
    body = [ins for _, ins in frame]
    # Only previous_game_state is checked against EndingGame in the transition.
    ending = rf"cmp BYTE PTR \[{root}\+(0x\w+)\],0x6"
    prev = only((int(m[1], 16) for ins in body if (m := re.fullmatch(ending, ins))), "previous_game_state")
    require(
        prev == mode + 1
        and all(
            any(re.fullmatch(rf"movzx \w+,BYTE PTR \[{root}\+{offset:#x}\]", ins) for ins in body)
            for offset in (mode, prev)
        )
        and f"cmp BYTE PTR [{replay}+{mode:#x}],0x4" in body
        and any(f"cmp BYTE PTR [{empty}+{prev:#x}],{tag}" in body for tag in ("0x8", "0xff")),
        "expected paired Replay and previous_game_state reads in process",
    )
    require(
        capture is None or any(
            (m := re.fullmatch(rf"mov (r\w+),QWORD PTR \[{owner}\+{writer:#x}\]", load))
            and check == f"cmp {m[1]},{absent}"
            for load, check in zip(body, body[1:])
        ),
        "missing matching writer presence check in process",
    )
    maker = video_receiver(start)
    require(
        any(
            ins == f"lea rdi,[{maker}+{writer:#x}]"
            or (ins == f"add {maker},{writer:#x}" and arg == f"mov rdi,{maker}")
            for (_, ins), (_, arg) in zip(start, start[1:])
        ),
        "on_start_video does not address the writer slot",
    )
    return dict(mode=mode, prev=prev, writer=writer, absent=absent, target=target)


def layout(button, player, start, live=None):
    """Recover release field offsets without DWARF. Reject ambiguous codegen."""
    root = root_register(button)
    stores = {}
    for _, ins in button:
        m = re.fullmatch(rf"mov BYTE PTR \[{root}\+(0x\w+)\],0x([0-4])", ins)
        if m:
            stores.setdefault(int(m[1], 16), set()).add(int(m[2]))
    mode = only((key for key, values in stores.items() if values == set(range(5))), "app_mode")
    if live:
        fields = direct_fields(mode, start=start, **live)
    else:
        fields = snapshot_fields([ins for _, ins in button], start, mode)

    # Only register stores to the replay receiver qualify. The clock read
    # happens to use the same displacement as tick in several builds.
    receiver = only(
        (m[1] for _, ins in player if (m := re.fullmatch(r"mov (r\w+),rdi", ins))), "replay receiver"
    )

    def field(size):
        pat = rf"mov {size} PTR \[{receiver}\+(0x\w+)\],(?!0x)\w+"
        return only(
            (int(m[1], 16) for _, ins in player if (m := re.fullmatch(pat, ins))), f"replay {size} store"
        )

    return dict(fields, cursor=field("QWORD"), tick=field("DWORD"))


def mute_fields(rows, update=()):
    """Locate the audio Rc and the two adjacent booleans before Master is updated."""
    body = [ins for _, ins in rows]
    rc, offset = only(
        ((m[1], int(m[2], 16)) for ins in body
         if (m := re.fullmatch(r"mov (r\w+),QWORD PTR \[rdi\+(0x\w+)\]", ins))),
        "audio receiver",
    )
    stores = rf"mov BYTE PTR \[{rc}\+(0x\w+)\],(\w+)"
    hidden, bit = only(
        ((int(m[1], 16), m[2]) for ins in body if (m := re.fullmatch(stores, ins))),
        "hidden mute assignment",
    )
    borrow = f"mov QWORD PTR [{rc}+0x10],0xffffffffffffffff"
    inline = f"or {bit},BYTE PTR [{rc}+{hidden - 1:#x}]"
    require(borrow in body, "missing audio borrow")
    if inline not in body:
        # The outlined update takes two scalars. Only the low byte of the
        # wide load is used. The trace still checks the actual Master writes.
        require(update and bit == "sil", "missing mute combination")
        tail = [
            borrow,
            f"mov BYTE PTR [{rc}+{hidden:#x}],sil",
            f"mov edi,DWORD PTR [{rc}+{hidden - 1:#x}]",
            "movzx esi,sil",
            f"call {update[0][0]:x}",
            f"inc QWORD PTR [{rc}+0x10]",
        ]
        index = body.index(borrow)
        require(
            [ins.partition(" <")[0] for ins in body[index:index + len(tail)]] == tail,
            "unexpected outlined mute arguments or borrow",
        )
        rows = [ins for _, ins in update]
        pos = 0
        for pair in (
            ["mov ebx,esi", "mov ebp,edi"],
            ["mov DWORD PTR [rsp],ebp", "mov DWORD PTR [rsp+0x4],ebx"],
            ["mov ebp,DWORD PTR [rsp+0x4]", "mov r12d,DWORD PTR [rsp]"],
            ["xor r15d,r15d", "or bpl,r12b", "setne r15b"],
            ["mov esi,r14d", "mov edx,r15d"],
        ):
            start = only(
                (i for i in range(pos, len(rows)) if rows[i:i + len(pair)] == pair),
                "outlined mute inputs and OR",
            )
            pos = start + len(pair)
        require(pos < len(rows) and rows[pos].startswith("call "), "missing mute call")
    return dict(audio=offset, hidden=hidden)


def release(library):
    names = subprocess.check_output(["nm", "-CS", "--defined-only", library], text=True, timeout=20)
    funcs = []
    for line in names.splitlines():
        cols = line.split(None, 3)
        if len(cols) == 4 and cols[2] in ("t", "T"):
            funcs.append((cols[3], (int(cols[0], 16), int(cols[1], 16))))

    def matches(pattern):
        return {sym for name, sym in funcs if re.search(pattern, name)}

    def find(pattern):
        return only(matches(pattern), pattern)

    methods = {
        "frame": r"(?:GraphwarRootNode as .*INode|INode for .*GraphwarRootNode)>::process$",
        "open": r"::GraphwarBackend>?::start_client_to_replay$",
        "button": r"::GraphwarRootNode>?::process_button_pressed$",
        "played": r"::GraphwarReplayPlayer>?::process$",
        "step": r"::GraphwarReplayPlayer>?::go_to_next_checkpoint$",
        "create": r"::GraphwarVideoWriter>?::new$",
        "disable": r"::GraphwarPlayScreenControl>?::disable_replay_buttons$",
        "enable": r"::GraphwarPlayScreenControl>?::enable_replay_buttons$",
        "mute": r"::AudioServer>::set_bus_mute$",
        "add": r"::GraphwarVideoWriter>?::add_frame$",
        "save": r"^MP4E_open$",
    }
    syms = {key: find(pattern) for key, pattern in methods.items()}
    start = find(r"::CommandBusHost>::on_start_video$")
    scopes = matches(r"::CommandBusHost>::with_video_target::<.*process_button_pressed.*>$")
    current = matches(r"::CommandBusHost>::on_video_target$")
    require(not (current and scopes), "ambiguous video target host")
    live = None
    if current:
        scope = only(current, "on_video_target")
        captures = matches(r"::GraphwarRootNode>?::capture_video_frame::<.*::GraphwarRootNode>$")
        live = dict(
            library=library,
            frame=disassemble(library, syms["frame"]),
            scope=disassemble(library, scope),
            capture=disassemble(library, only(captures, "capture")) if captures else None,
        )
    fields = layout(
        disassemble(library, syms["button"]),
        disassemble(library, syms["played"]),
        disassemble(library, start),
        live,
    )
    hidden = disassemble(library, find(r"::CommandBusHost>::on_set_hidden_muted$"))
    updates = matches(r"::GraphwarAudioControl>?::update_muted$")
    update = disassemble(library, only(updates, "update_muted")) if updates else ()
    fields.update(mute_fields(hidden, update))
    sites = {key: sym[0] for key, sym in syms.items()}
    direct = matches(r"::GraphwarBackend>?::get_next_clip_checkpoint$")
    returns = None
    if direct:
        sites["query"] = only(direct, "clip query")[0]
    else:
        clock = find(r"::GraphwarModuleContainer>?::get_module::<.*::GraphwarTickHandler>$")
        require(current or scopes, "clip query inlined without a target scope")
        returns = []
        bodies = [live["scope"]] if live else [disassemble(library, scope) for scope in sorted(scopes)]
        for lines in bodies:
            for (_, ins), (ret, _) in zip(lines, lines[1:]):
                if re.match(rf"call {clock[0]:x}\b", ins):
                    returns.append(ret)
        require(len(returns) == 1, "expected one direct target clock lookup")
        sites["query"] = clock[0]
    require(len(set(sites.values())) == len(sites), "aliased trace entry points")
    return dict(lib=library.name, sites=sites, fields=fields, queryReturns=returns)


def source(target):
    config = {"queryReturns": None, **target}
    return "const {lib, sites, fields, queryReturns} = " + json.dumps(config) + ";\n" + TRACE


def same(actual, expected, where):
    if actual == expected:
        return
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in expected:
            require(key in actual, f"{where}.{key}: missing")
            same(actual[key], expected[key], where + "." + key)
        require(
            actual.keys() == expected.keys(),
            f"{where}: unexpected fields {actual.keys() - expected.keys()}",
        )
    elif isinstance(expected, list) and isinstance(actual, list):
        for idx, (a, b) in enumerate(zip(actual, expected)):
            same(a, b, f"{where}[{idx}]")
        require(len(actual) == len(expected), f"{where}: expected {expected!r}, got {actual!r}")
    else:
        raise ValueError(f"{where}: expected {expected!r}, got {actual!r}")


READY = dict(play=True, popup=False, save=True, disabled=False, mute=False)
BUSY = dict(READY, save=False, mute=True)
LEFT = dict(READY, play=False, save=False)


def check_mouse(scene, key):
    row = scene.get(key, {})
    for field, value in dict(
        visible=True,
        disabled=False,
        inside=True,
        center_hit=True,
        icon=True,
        input=[True, False],
        pressed=1,
    ).items():
        same(row.get(field), value, f"scene.{key}.{field}")


def detached(target, writer=False, prev=None):
    return dict(mode=4, prev=prev, client=False, player=False, target=target, writer=writer)


def check_master(row, bit, label):
    """With a clean profile, manual mute stays off during the whole export."""
    expected = [] if bit is None else [[0, bit, 0, bit]]
    same(row["mutes"], expected, label + ".Master")
    calls = [call for call in row["calls"] if call.startswith("hidden")]
    same(calls, [] if bit is None else [f"hidden{bit}"], label + ".hidden")


def review(rows, scene, media, prior, native, reference=None):
    """Check observed invariants and compare each frame to its live counterpart."""
    last = 51 if prior else 9
    old = 83913 if prior else 0
    dispatch, exit_frame = last + 4, last + 7
    labels = {
        0: "open",
        5: "next",
        last: "disconnect",
        dispatch: "clip",
        dispatch + 1: "clip+1",
        dispatch + 2: "clip+2",
        exit_frame: "exit",
        exit_frame + 1: "exit+1",
        exit_frame + 2: "exit+2",
    }
    if prior:
        labels[9] = "prior clip"
    same(scene["viewport"], [768, 464], "viewport")
    require(rows, "no native frames after replay selection")
    require(rows[0].get("none") in ((8,) if native else (8, 255)), "unexpected menu state tag")
    rows = [{k: v for k, v in row.items() if k != "none"} for row in rows]

    # The fresh user profile starts unmuted and no command toggles user mute.
    # Completion and exit each write Master even when it is already unmuted.
    writes = {dispatch: 1, exit_frame: 0}
    if prior:
        writes.update({9: 1, 50: 0})
    else:
        writes[dispatch + 1] = 0

    def inspect(i, expected):
        label = f"frame {i} ({labels.get(i, 'playback')})"
        require(i < len(rows), label + ": missing")
        row = rows[i]
        for key, value in expected.items():
            same(row.get(key), value, label + "." + key)
        check_master(row, writes.get(i), label)
        if reference is not None:
            same(row, reference[i], label)

    for i in range(last + 1):
        cmd = ["next"] if i in (5, last) else ["clip"] if prior and i == 9 else []
        exp = dict(commands=cmd)
        if i in (0, 5, last):
            point = {0: [83649, 178], 5: [83873, 181], last: [86581, 204]}[i]
            if i == 5:
                check_mouse(scene, "first")
            if i == last:
                check_mouse(scene, "second")
            exp.update(
                played=point,
                end=detached(old, prev=7)
                if i == last
                else dict(mode=4, prev=5, client=True, player=True, target=0, writer=False),
            )
        if prior and i == 9:
            check_mouse(scene, "prior")
            exp["played"] = [83873, 181]
        inspect(i, exp)
        row = rows[i]
        same(row["calls"].count("step"), int(i in (0, 5, last)), f"frame {i}.step count")
        same(row["calls"].count("open"), int(i == 0), f"frame {i}.open count")
        same(row["calls"].count("query"), int(prior and i == 9), f"frame {i}.clip query count")
        same(row["calls"].count("create"), int(prior and i == 9), f"frame {i}.create count")
        same(row["calls"].count("add"), int(prior and 10 <= i <= 50), f"frame {i}.capture count")
        same(row["calls"].count("save"), int(prior and i == 50), f"frame {i}.save count")
        if prior and 9 <= i <= 50:
            same(row["end"]["writer"], i < 50, f"frame {i}.prior writer")
            same(row["end"]["target"], old, f"frame {i}.prior target")
        if prior and i == 50:
            same(scene["restored"], READY, "prior clip controls")

    def idle():
        return dict(commands=[], calls=[], played=None, end=detached(old))

    for i in range(last + 1, dispatch):
        inspect(i, idle())
    same(scene["before"], READY, "before disconnected clip")
    check_mouse(scene, "click")
    inspect(
        dispatch,
        dict(
            commands=["clip"],
            before=detached(old),
            played=None,
            end=detached(old, True),
            calls=["create", "disable", "hidden1"],
        ),
    )
    same(len(scene["after"]), 3, "clip UI frames")
    same(scene["after"][0], BUSY, "clip UI")
    for dt in (1, 2):
        calls = ["add"] if prior else ["add", "save", "enable", "hidden0"] if dt == 1 else []
        inspect(dispatch + dt, dict(commands=[], played=None, calls=calls, end=detached(old, prior)))
        same(scene["after"][dt], BUSY if prior else READY, f"clip+{dt} UI")
    check_mouse(scene, "exit")
    inspect(
        exit_frame,
        dict(
            commands=["exit"],
            before=detached(old, prior),
            played=None,
            calls=["add", "hidden0"] if prior else ["hidden0"],
            end=detached(old),
        ),
    )
    same(len(scene["recovery"]), 3, "exit UI frames")
    same(scene["recovery"][0], LEFT, "exit UI")
    for dt in (1, 2):
        inspect(exit_frame + dt, idle())
        same(scene["recovery"][dt], LEFT, f"exit+{dt} UI")
    same(len(rows), exit_frame + 3, "total processed frames")
    same(media, [True], "nonempty MP4 outputs")
    return rows


def run(work, env, program, script, target, prior, reference=None):
    from replay_start_scene import trace_selection

    native = target is NATIVE
    case = ("original" if native else "rebuilt") + ("-prior" if prior else "-fresh")
    home = work / case
    home.mkdir()
    for name in ("Pictures", "CONFIG", "CACHE", "DATA", "runtime"):
        (home / name).mkdir(mode=0o700)
    (home / "CONFIG/user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Pictures"\n')
    go = home / "go"
    env = dict(
        env,
        HOME=str(home),
        GW2_GO=str(go),
        GW2_PRIOR=str(int(prior)),
        GW2_REPLAY=str(SAMPLE),
        XDG_RUNTIME_DIR=str(home / "runtime"),
        XDG_DATA_HOME=str(home / "DATA"),
        XDG_CONFIG_HOME=str(home / "CONFIG"),
        XDG_CACHE_HOME=str(home / "CACHE"),
        TMPDIR=str(home),
    )
    cmd = [
        *program,
        "--display-driver",
        "x11",
        "--rendering-method",
        "gl_compatibility",
        "--audio-driver",
        "Dummy",
        "--windowed",
        "--resolution",
        "768x464",
        "--max-fps",
        "40",
        "--disable-crash-handler",
        "--quit-after",
        "480",
        "--script",
        script,
        "--",
        "--broker-address=127.0.0.1:9",
        "--logger-port=0",
        "--crash-report-address=127.0.0.1:9",
    ]
    messages, log, status = trace_selection(home, cmd, env, go, source(target))
    result = [json.loads(line[11:]) for line in log.splitlines() if line.startswith("CLIP_PROBE ")]
    require(
        status == 0 and len(result) == 1 and "SCRIPT ERROR:" not in log and "panicked at" not in log,
        f"scene failed (status={status}, reports={len(result)}), raw child logs suppressed",
    )
    for msg in messages:
        require(msg["type"] == "send", f"native trace failure on line {msg.get('lineNumber', '?')}")
    rows = [msg["payload"] for msg in messages]
    muted = []
    for i, row in enumerate(rows):
        sites = row.pop("muteSites")
        require(len(sites) == len(row["mutes"]), "missing mute sites")
        if sites:
            muted.append((i, sites, row["mutes"]))
    print(case, "Master bus writes", muted, flush=True)
    media = [p.stat().st_size > 0 for p in (home / "Pictures").rglob("*.mp4")]
    tail = [
        (i, r["commands"], r["calls"], r["end"]["writer"], r["end"]["target"])
        for i, r in enumerate(rows)
        if i >= (55 if prior else 13)
    ]
    print(
        case,
        "frame/commands/calls/writer/target",
        json.dumps(tail, separators=(",", ":")),
        "nonempty MP4s",
        sum(media),
        flush=True,
    )
    checked = review(rows, result[0], media, prior, native, reference)
    print(case, "PASS", len(rows), "frames including exit+1 and exit+2", flush=True)
    return checked


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def private_stage():
    value = os.environ.get("GW2_CLIP_TMPDIR")
    require(value and Path(value).is_absolute(), "set GW2_CLIP_TMPDIR to an absolute tmpfs mount")
    stage = Path(value)
    require(
        not stage.is_symlink()
        and stage.is_mount()
        and subprocess.check_output(["stat", "-f", "-c", "%T", stage], timeout=2).strip() == b"tmpfs",
        "GW2_CLIP_TMPDIR must be a private tmpfs mount",
    )
    require(
        stage.samefile("/tmp"), "also bind the empty tmpfs to /tmp for Xvfb sockets, or mount it at /tmp"
    )
    require(not any(stage.iterdir()), "refusing nonempty GW2_CLIP_TMPDIR")
    require({n for _, n in socket.if_nameindex()} == {"lo"}, "loopback-only network namespace required")
    return stage.resolve()


def prepared(work, client):
    engine = Path(shutil.copy(GODOT, work / "Graphwar.x86_64"))
    for name, expected in FILES.items():
        copy = Path(shutil.copy(GAME / name, work / name))
        require(digest(copy) == expected, f"original digest mismatch for {name}")
    yield NATIVE, [engine, "--main-pack", work / "Graphwar.pck"]
    if client is not None:
        require(
            (client / "project.godot").is_file() and (client / LIB).is_file(),
            "--client needs a prepared project and release video library",
        )
        require(client.resolve() not in work.parents, "cannot snapshot a parent of the staging directory")
        local = shutil.copytree(client, work / "client")
        print("snapshot", LIB, digest(local / LIB), flush=True)
        yield release(local / LIB), [GODOT, "--path", local]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="launch both fresh and prior scenarios")
    action.add_argument("--symbols-only", action="store_true", help="offline analysis only")
    parser.add_argument("--client", type=Path, help="also check the release project in this directory")
    args = parser.parse_args()
    require(__debug__, "do not use -O")
    require(digest(SAMPLE) == DIGEST, "frozen replay hash mismatch")
    if args.symbols_only:
        for name, expected in FILES.items():
            require(digest(GAME / name) == expected, f"original digest mismatch for {name}")
        print("pinned Linux inputs and replay SHA-256 OK")
        if args.client:
            path = args.client / LIB
            report = release(path)
            print("release SHA-256", digest(path))
            print(json.dumps(report, sort_keys=True))
        return 0
    stage = private_stage()
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=stage, prefix="clip-") as directory:
        work = Path(directory)
        os.environ.clear()
        os.environ.update(
            PATH="/usr/bin:/bin",
            LANG="C.UTF-8",
            HOME=directory,
            TMPDIR=directory,
            GODOT_SILENCE_ROOT_WARNING="1",
            GW2_BROKER_ADDR="off",
            LP_NUM_THREADS="3",
        )
        tempfile.tempdir = directory
        programs = list(prepared(work, args.client))
        import frame_capture as frames

        script = work / "check.gd"
        script.write_text(SCENE, encoding="utf-8")
        server, display, env, out = frames.start_xvfb(find_free_display_num(192, 240), work / "display.log")
        failed = False
        try:
            env["DISPLAY"] = display
            require(
                frames.wait_display(display, env, seconds=10) and server.poll() is None,
                "Xvfb startup failed",
            )
            for prior in (False, True):
                expected = None
                for target, command in programs:
                    try:
                        expected = run(work, env, command, script, target, prior, expected)
                    except (ValueError, RuntimeError, KeyError, subprocess.TimeoutExpired) as exc:
                        failed = True
                        case = "prior" if prior else "fresh"
                        print(f"FAIL {target['lib']} {case}: {exc}", file=sys.stderr, flush=True)
                        # Never compare against a failed reference. Still
                        # exercise the other independently bounded scenario.
                        break
        finally:
            frames.kill_proc(server)
            out.close()
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Probe setup failed: {exc}")
