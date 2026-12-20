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
        layout = debug_layout(path, {
            "gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl":
                ("view_functions_label",),
        })
        offset, panel_offset = layout["view_functions_label"], layout["play_screen_control"]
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
        methods = dict(process=find(ctrl+"process"), clear=find(ctrl+"clear_state"),
                       debug=find(ctrl+"append_debug_text"))
        rt = "::RichTextLabel>::"
        writes = dict(entry=find(ctrl+"append_function_entry"),
                      size=find("::Control>::get_size"), color=find(rt+"push_color"),
                      font=find(rt+"push_font_size"), outline_size=find(rt+"push_outline_size"),
                      outline=find(rt+"push_outline_color"), str=find(rt+"append_text::<&str>"),
                      pop=find(rt+"pop"), clear=find(rt+"clear"))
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
