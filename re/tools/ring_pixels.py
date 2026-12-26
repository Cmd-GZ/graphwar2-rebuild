#!/usr/bin/env python3
"""Compare RGBA pixels in the live EntityDrawer bounds on Linux Vulkan Forward+.

Run both projects in one Godot executable with an isolated home and X display.
Only the tick getter inside EntityDrawer.draw sees the substitute clock. Render
the same board again without the drawer's own primitives as a negative control.
The text caret can blink outside the board, so report full-frame deltas apart.
"""

import argparse
import json
import struct
import subprocess
from hashlib import sha256
from pathlib import Path

from entity_ring_scene import NATIVE, REPLAY_READY, SUFFIXES, recording, scenario
from frame_capture import kill_proc, start_xvfb, wait_display
from godot_pair import isolated_home, pair
from replay_start_scene import trace_selection

SCENE = (
    REPLAY_READY
    + r"""
    button.emit_signal("pressed")
    for frame in 18:
        await process_frame
    if not main.find_child("PlayScreen",true,false).is_visible_in_tree():
        quit(7)
        return
    var controls=main.find_children("*","EntityDrawer",true,false)
    var board: Control
    for item in controls:
        if item.is_visible_in_tree():
            board=item
    if board==null:
        print("NOBOARD ",controls)
        quit(8)
        return
    var r:=board.get_global_rect()
    print("VIEW ", JSON.stringify([int(ceil(r.position.x)),int(ceil(r.position.y)),
        int(floor(r.end.x)),int(floor(r.end.y)),root.msaa_2d,RenderingServer.get_current_rendering_method()]))
    # Change only the drawer's own modulate. The sprites and labels remain visible.
    for i in 3:
        board.self_modulate = Color.WHITE if i!=1 else Color(1,1,1,0)
        board.queue_redraw()
        for n in 2:
            await RenderingServer.frame_post_draw
        var image=root.get_texture().get_image()
        image.convert(Image.FORMAT_RGBA8)
        var file=FileAccess.open(go+str(i)+".bin",FileAccess.WRITE)
        file.store_32(image.get_width())
        file.store_32(image.get_height())
        file.store_buffer(image.get_data())
        file.close()
    print("RINGPIXELS")
    quit()
"""
)

CLOCK = r"""
const base=Process.getModuleByName(library).base;
let current=null, draws=0, clocks=0, arcs=0;
Interceptor.attach(base.add(at.arc),{
    onEnter(){ if(current===this.threadId) arcs++; }
});
Interceptor.attach(base.add(at.draw),{
    onEnter(){
        current=this.threadId;
        this.previous=clocks;
        draws++; arcs=0;
    },
    onLeave(){
        current=null;
        if (clocks>this.previous) send([draws,clocks-this.previous,arcs]);
    }
});
// Restrict the substitute clock to the active draw method.
Interceptor.attach(base.add(at.tick),{
    onEnter(args){
        if (current!==this.threadId) return;
        this.p=args[0];
        this.saved=this.p.readByteArray(68);
        // Seed closing_ticks with two draws before sampling the fully closed ring.
        const early=closed && clocks<2;
        const tick=early ? 3100 : whole;
        const epoch=13*1000000000-1, elapsed=tick*16666666;
        function instant(p,ns) {
            p.writeU64(Math.floor(ns/1000000000));
            p.add(8).writeU32(ns%1000000000);
        }
        instant(this.p,epoch);
        instant(this.p.add(16),elapsed);
        instant(this.p.add(32),epoch+elapsed+(early ? 1 : remainder));
        this.p.add(64).writeU32(tick);
        clocks++;
    },
    onLeave(){
        if (this.saved) this.p.writeByteArray(this.saved);
    }
});
"""


def require(condition, message=""):
    if not condition:
        raise AssertionError(message)


def symbols(lib):
    rows = subprocess.check_output(["nm", "-CS", "--defined-only", lib], text=True).splitlines()
    result = {}
    for key in ("draw", "tick", "arc"):
        [pc] = [int(line.split()[0], 16) for line in rows if line.endswith(SUFFIXES[key])]
        result[key] = pc
    return result


def run(home, program, client, display, script, mode, instant):
    env = isolated_home(home)
    env.pop("WAYLAND_DISPLAY", None)
    go = home / "go"
    records = scenario(mode)
    if not instant[2]:
        records[-1] = {"GameStateInfo": {"game_state": "WaitingForFunctions"}}
    env.update(GW2_REPLAY=str(recording(home, records)), GW2_GO=str(go), DISPLAY=display)
    library = "libgw2_rebuild.so" if client else "libgraphwarrust.so"
    at = symbols(client / library) if client else {key: NATIVE[key] for key in ("draw", "tick", "arc")}
    params = dict(library=library, at=at, whole=instant[0], remainder=instant[1], closed=instant[2])
    js = "const {library,at,whole,remainder,closed}=" + json.dumps(params) + ";\n" + CLOCK
    cmd = [
        *program,
        "--display-driver",
        "x11",
        "--audio-driver",
        "Dummy",
        "--disable-crash-handler",
        "--script",
        script,
        "--resolution",
        "1920x1160",
        "--position",
        "0,0",
        "--max-fps",
        "60",
        "--",
        "--broker-address=127.0.0.1:9",
        "--logger-port=0",
        "--crash-report-address=127.0.0.1:9",
    ]
    rows, log, status = trace_selection(home, cmd, env, go, js)
    if status or "RINGPIXELS" not in log or "ERROR:" in log or "panicked at" in log:
        raise RuntimeError((status, home.name, log[-1500:], rows[:3]))
    renderer = next(line for line in log.splitlines() if " - Using Device" in line)
    require(renderer.startswith("Vulkan") and "Forward+" in renderer, renderer)
    [bounds] = [json.loads(line[5:]) for line in log.splitlines() if line.startswith("VIEW ")]
    x0, y0, x1, y1, samples, method = bounds
    require(
        (samples, method) == (2, "forward_plus") and 0 <= x0 < x1 <= 1920 and 0 <= y0 < y1 <= 1160,
        (bounds),
    )
    expect = 9 if mode == "SimultaneousTurns" else 3
    require(
        len(rows) >= 6 and all(m["type"] == "send" and m["payload"][1:] == [1, expect] for m in rows),
        rows[:7],
    )
    pictures = [(home / f"go{i}.bin").read_bytes() for i in range(3)]
    require(
        all(
            struct.unpack("<II", p[:8]) == (1920, 1160) and len(p) == 1920 * 1160 * 4 + 8
            for p in pictures
        )
    )
    pictures = [memoryview(p)[8:] for p in pictures]
    board = [
        b"".join(p[4 * (1920 * y + x0) : 4 * (1920 * y + x1)] for y in range(y0, y1)) for p in pictures
    ]
    require(board[0] == board[2], ("unstable", mode, home.name, delta(board[0], board[2])))
    layer = delta(board[0], board[1])
    require(layer > 0, ("no ring pixels", mode, home.name))
    return renderer, bounds, pictures, board, layer


def delta(a, b):
    x, y = (memoryview(p).cast("I") for p in (a, b))
    return sum(u != v for u, v in zip(x, y, strict=True))


def full_delta(a, b):
    x, y = (p.cast("I") for p in (a, b))
    if a == b:
        return (0, None)
    different = [i for i, (u, v) in enumerate(zip(x, y, strict=True)) if u != v]
    first, last = divmod(different[0], 1920)[0], divmod(different[-1], 1920)[0]
    columns = [i % 1920 for i in different]
    return (len(different), (min(columns), first, max(columns) + 1, last + 1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--display-num", type=int, default=191)
    parser.add_argument(
        "--witness-only", action="store_true", help="only the first simultaneous open ring"
    )
    parser.add_argument("--check", action="store_true", required=True)
    opts = parser.parse_args()
    with pair(opts.client, snapshot_client=True) as (work, orig, player):
        script = work / "rpx.gd"
        script.write_text(SCENE)
        xvfb, disp, env, xlog = start_xvfb(opts.display_num, work / "display.log")
        try:
            require(wait_display(disp, env) and xvfb.poll() is None)
            signatures = {}
            print("player", sha256((work / "client" / "libgw2_rebuild.so").read_bytes()).hexdigest())
            for mode in ("SimultaneousTurns", "SequentialTurns"):
                hidden = set()
                layers = []
                for n, instant in enumerate(
                    [(124241, 2118198, False), (3214, 3537586, True), (492881, 3705112, False)]
                ):
                    label = f"{mode}-{n}"
                    print(label, instant, flush=True)
                    a = run(work / ("orig-" + label), orig, None, disp, script, mode, instant)
                    b = run(
                        work / ("ours-" + label), player, work / "client", disp, script, mode, instant
                    )
                    print(a[0], a[1])
                    print(
                        "changed",
                        a[4],
                        b[4],
                        "board",
                        *[delta(p, q) for p, q in zip(a[3], b[3], strict=True)],
                        "full",
                        *[full_delta(p, q) for p, q in zip(a[2], b[2], strict=True)],
                        flush=True,
                    )
                    require(a[:2] == b[:2], ("renderer or bounds", a[:2], b[:2]))
                    if a[3:] != b[3:]:
                        for phase, (p, q) in enumerate(zip(a[3], b[3], strict=True)):
                            if p == q:
                                continue
                            pos = (
                                next(i for i, (x, y) in enumerate(zip(p, q, strict=True)) if x != y) // 4
                            )
                            x0, y0, x1 = a[1][:3]
                            dy, dx = divmod(pos, x1 - x0)
                            print(
                                "first mismatch",
                                phase,
                                (x0 + dx, y0 + dy),
                                p[4 * pos : 4 * pos + 4].hex(),
                                q[4 * pos : 4 * pos + 4].hex(),
                                flush=True,
                            )
                        raise AssertionError(("ring pixels", label))
                    hidden.add(sha256(a[3][1]).hexdigest())
                    layers.append(a[4])
                    signatures[label] = sha256(a[3][0]).hexdigest()
                    print(
                        "visible", signatures[label], "hidden", sha256(a[3][1]).hexdigest(), flush=True
                    )
                    if opts.witness_only:
                        return
                require(len(hidden) == 1, ("different backgrounds", mode, hidden))
                require(layers[1] > max(layers[0], layers[2]), ("closed vs open", mode, layers))
            require(len(set(signatures.values())) == 6)
        finally:
            kill_proc(xvfb)
            xlog.close()


if __name__ == "__main__":
    main()
