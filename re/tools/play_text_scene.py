#!/usr/bin/env python3
"""Check which RichTextLabel handle receives formula and media output."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from godot_pair import REPO_ROOT, pair
import play_screen_scene as panel
import replay_export_scene as export
from replay_start_scene import debug_layout


JS = r'''
const base = Process.getModuleByName(library).base;
const watch = (off, f) => Interceptor.attach(base.add(off), f);
let frame, root;

// A release build can inline clear_state into the root's frame callback.
watch(tick, {
    onEnter(args) { root = {tid:this.threadId, slot:args[0].add(panelOffset)}; },
    onLeave() { root = null; }
});

for (const [method, pc] of Object.entries(methods)) {
    watch(pc, {
        onEnter(args) {
            const self = args[0];
            frame = {tid:this.threadId, label:self.add(offset), ops:[]};
            this.row = [method, self.sub(8).readS64().toNumber(), frame.ops];
        },
        onLeave() {
            if (frame.ops.length > 0) send(this.row);
            frame = null;
        }
    });
}
for (const [name, pc] of Object.entries(writes)) {
    watch(pc, {
        onEnter(args) {
            if (!frame) {
                if (name !== 'clear' || !root || root.tid !== this.threadId) return;
                const rc = root.slot.readPointer();
                if (!rc.isNull() && args[0].equals(rc.add(24+offset)))
                    send(['clear', rc.add(16).readS64().toNumber(), [['clear', true]]]);
                return;
            }
            if (frame.tid !== this.threadId) return;
            const direct = args[0].equals(frame.label);
            let data = [];
            let op = name;
            if (name === 'font' || name === 'outline_size') data.push(args[1].toInt32());
            if (name === 'outline' || name === 'color') {
                for (let i = 0; i < 4; ++i) data.push(args[1].add(i*4).readU32());
            }
            if (name === 'string' || name === 'str') {
                op = 'append';
                const owned = name === 'string';
                const size = owned ? args[1].add(16).readU64().toNumber() : args[2].toUInt32();
                const p = owned ? args[1].add(8).readPointer() : args[1];
                data.push(size < 4096 ? p.readUtf8String(size) : 'oversize');
            }
            frame.ops.push([op, direct, ...data]);
        }
    });
}
'''


def inline_layout(path, tick, process, clear, outlined=None):
    """Locate the same Rc<RefCell<panel>> at both calls in the optimized root."""
    from capstone import CS_ARCH_X86, CS_MODE_64, Cs
    from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RDI, X86_REG_RIP
    from player_machine import Machine

    vm = Machine(path)
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    end = min(pc for pc, _ in vm.symbols if pc > tick)
    code = list(cs.disasm(vm.rd(tick, end - tick), tick))

    def target(ins):
        if ins.mnemonic in ("call", "jmp"):
            op = ins.operands[0]
            if op.type == X86_OP_IMM:
                return op.imm
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return vm.relative_slots.get(ins.address + ins.size + op.mem.disp)
        return None

    def borrowed(callee, distance):
        [i] = [j for j, ins in enumerate(code) if target(ins) == callee]
        # clear_state can receive the same panel through a temporary register.
        if callee == outlined and code[i - 1].mnemonic == "mov":
            distance += 1
        j = i - distance
        assert j > 0
        # The clear arm may keep the root alive in RBX across the call,
        # with a register copy between TEST and the empty-slot branch.
        split = callee == clear and code[j].mnemonic == "test"
        fetch = code[j - int(split)]
        assert fetch.mnemonic == "mov" and fetch.operands[1].type == X86_OP_MEM
        slot = fetch.operands[1].mem
        rc = fetch.reg_name(fetch.operands[0].reg)
        assert slot.base and not slot.index and slot.disp in (0x1c8, 0x16c8)
        if split:
            assert (code[j+1].mnemonic, code[j+1].op_str) == ("mov", "rbx, rdx")
            assert fetch.reg_name(slot.base) == "rdx" and rc not in ("rbx", "rdx")
        guard = [code[j + 1 - int(split)], code[j + 3], code[j + 5]]
        assert [(k.mnemonic, k.op_str) for k in guard] == [
            ("test", f"{rc}, {rc}"), ("cmp", f"qword ptr [{rc} + 0x10], 0"),
            ("mov", f"qword ptr [{rc} + 0x10], 0xffffffffffffffff")]
        assert (code[j+2].mnemonic, code[j+4].mnemonic) == ("je", "jne")
        return i, rc, slot.disp

    i, panel, slot = borrowed(clear, 12)
    j, other, again = borrowed(process, 13)
    assert i < j and slot == again
    assert code[j-4].mnemonic == "lea" and code[j-4].op_str == f"rdi, [{other} + 0x18]"
    field, recv = code[i-6], code[i-1]
    assert recv.mnemonic == "mov" and recv.op_str.startswith("rdi, ")
    label = recv.op_str.split(", ")[1]
    assert field.mnemonic == "lea" and field.op_str == f"{label}, [{panel} + 0x50]"
    assert code[i-3].op_str == recv.op_str and code[i-3].mnemonic == "mov"
    rtti = target(code[i-2])
    assert any(pc == rtti and name.endswith("::RichTextLabel>>::check_rtti") for pc, name in vm.symbols)
    assert (code[i+1].mnemonic, code[i+1].op_str) == ("inc", f"qword ptr [{panel} + 0x10]")
    if outlined is not None:
        # The feedback and deadline branches need not inline the same method.
        h, receiver, second_slot = borrowed(outlined, 7)
        assert h < i and second_slot == slot
        arg, reg = code[h - 1], "rdi"
        if arg.mnemonic == "mov":
            dst, src = arg.operands
            assert dst.type == X86_OP_REG and dst.reg == X86_REG_RDI
            assert src.type == X86_OP_REG and src.size == 8
            reg = arg.reg_name(src.reg)
            assert reg not in (receiver, "rdi", "rsp")
            arg = code[h - 2]
        assert (arg.mnemonic, arg.op_str) == ("lea", f"{reg}, [{receiver} + 0x18]")
        assert (code[h+1].mnemonic, code[h+1].op_str) == ("inc", f"qword ptr [{receiver} + 0x10]")
        block = list(cs.disasm(vm.rd(outlined, 38), outlined))
        assert [ins.mnemonic for ins in block] == [
            "push", "mov", "add", "lea", "mov", "mov", "call", "mov", "pop", "jmp"]
        assert [block[n].op_str for n in (0, 1, 2, 5, 7, 8)] == [
            "rbx", "rbx, rdi", "rbx, 0x38", "rdi, rbx", "rdi, rbx", "rbx"]
        assert target(block[6]) == rtti and target(block[9]) == clear
    return 0x50 - 0x18, slot


def source(client=None):
    library = "libgraphwarrust.so"
    offset, panel_offset, tick = 0x38, 0x16c8, 0x3a5760
    methods = dict(process=0x3dcbb0, clear=0x3d8fd0, debug=0x3d93c0)
    writes = dict(entry=0x3d9590, color=0x8b21a0, size=0x8925f0, font=0x8b2450,
                  outline_size=0x8b2720, outline=0x8b29d0, string=0x3eb2f0, str=0x3eb5d0,
                  pop=0x8b2c80, clear=0x8b2f10)
    if client:
        library = "libgw2_rebuild.so"
        path = client / library
        rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        def find(suffix):
            hits = {int(line.split()[0], 16) for line in rows if line.endswith(suffix)}
            assert len(hits) == 1, (suffix, hits)
            return hits.pop()

        frame = [int(r.split()[0], 16) for r in rows
                 if re.search(r"(?:GraphwarRootNode as .*INode|INode for .*GraphwarRootNode)>::process$", r)]
        assert len(frame) == 1, frame
        tick, = frame
        ctrl = "GraphwarPlayScreenControl>::"
        methods = dict(process=find(ctrl+"process"),
                       debug=find(ctrl+"append_debug_text"))
        rt = "::RichTextLabel>::"
        writes = dict(entry=find(ctrl+"append_function_entry"),
                      size=find("::Control>::get_size"), color=find(rt+"push_color"),
                      font=find(rt+"push_font_size"), outline_size=find(rt+"push_outline_size"),
                      outline=find(rt+"push_outline_color"), str=find(rt+"append_text::<&str>"),
                      pop=find(rt+"pop"), clear=find(rt+"clear"))
        if any(line.endswith(ctrl+"clear_state") for line in rows):
            methods["clear"] = find(ctrl+"clear_state")
        sections = subprocess.check_output(["readelf", "-SW", path], text=True)
        if "clear" in methods and ".debug_info " in sections:
            layout = debug_layout(path, {
                "gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl":
                    ("view_functions_label",),
            })
            offset, panel_offset = layout["view_functions_label"], layout["play_screen_control"]
        else:
            offset, panel_offset = inline_layout(path, tick, methods["process"], writes["clear"], methods.get("clear"))
        string = rt + "append_text::<&alloc::string::String>"
        if any(line.endswith(string) for line in rows):
            writes["string"] = find(string)
    return "const {library,offset,methods,writes,tick,panelOffset} = " + json.dumps(
        dict(library=library, offset=offset, methods=methods, writes=writes, tick=tick,
             panelOffset=panel_offset)) + ";\n" + JS


def checked(rows, home=None):
    media = []
    for kind, guard, ops in rows:
        assert guard == -1 and ops, (kind, guard, ops)
        assert all(op[1] for op in ops), (kind, ops)
        sequence = [op[0] for op in ops]
        style = ["color", "size", "font", "outline_size", "outline"]
        if kind == "debug":
            assert sequence == style + ["append"]*2 + ["pop"]*3, ops
            assert ops[6][2] == "\n"
            path = Path(ops[5][2])
            assert path.parent == home / "Pictures" / "Graphwar" and path.is_file(), path
            assert re.fullmatch(r"graphwar_[0-9]+\.(?:mp4|png)", path.name)
            media.append(path)
            # Only the fresh home and Unix seconds vary in a saved path.
            ops[5][2] = path.suffix
        elif kind == "clear":
            assert sequence == ["clear"], sequence
        else:
            assert kind == "process"
            entry = ["entry"] + style + ["append"]*4 + ["pop"]*4
            assert sequence == ["clear"] + entry*sequence.count("entry"), sequence
    counts = [len(ops) for _, _, ops in rows]
    if home is not None:
        assert counts == [1, 1, 1, 1, 10, 1, 1, 1, 10, 1, 10], counts
        assert len(set(media)) == 3 and [p.suffix for p in media] == [".mp4", ".mp4", ".png"]
    else:
        assert counts == [1, 15, 29, 43, 1, 1, 1] and not media, counts
    return rows


def main():
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client",
                        help="use an unstripped build with video-codecs")
    parser.add_argument("--check", required=True, action="store_true")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        original_js, candidate_js = source(), source(rebuilt[-1])
        script = work / "panel.gd"
        script.write_text(panel.SCENE)
        a = panel.run(work / "functions-a", original, script, False, trace=original_js)
        b = panel.run(work / "functions-b", rebuilt, script, False, trace=candidate_js)
        panel.compare(a, b, True)
        assert checked(a[1]) == checked(b[1]), (a[1], b[1])
        print(sum(len(r[2]) for r in a[1]), "calls on the controller's label, including six formula entries")

        script = work / "save.gd"
        script.write_text(export.SCENE)
        xvfb, display, env, log = export.frames.start_xvfb(
            export.find_free_display_num(192, 240), work / "display.log")
        try:
            if not export.frames.wait_display(display, env):
                raise RuntimeError("Private Xvfb did not start.")
            left, right = work / "save-a", work / "save-b"
            ui, media, rows = export.run(left, original, script, display, original_js)
            other_ui, files, other_rows = export.run(right, rebuilt, script, display, candidate_js)
        finally:
            export.frames.kill_proc(xvfb)
            log.close()
        assert ui == other_ui and media == files and [n for *_, n in media] == [4, 89, 1]
        assert checked(rows, left) == checked(other_rows, right), (rows, other_rows)
        print(sum(len(r[2]) for r in rows), "calls on the controller's label, two videos and one screenshot")


if __name__ == "__main__":
    main()
