"""Read the Linux 4.7.2 resampler in an isolated child started by audio_mix_scene.

Use four hardware execution breakpoints. Report counts plus numeric inputs on a stop. The generator
tag is a type observation at the sample site, not an object lifetime proof.
"""

import hashlib
import json
import time
from collections import Counter
from pathlib import Path

SHA = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
SET_RATE, RATE, ENTER, STEP = 0xE74A10, 0x3B93CF0, 0x3AF3EC5, 0x3AF3F10
PLAYBACK, GENERATOR = 0x81962A8, 0x818EB60
MAX_STOPS = 32768
HZ16, ONE, HZ44 = 0x467A0000, 0x3F800000, 0x472C4400


def stopped(reason, step, sample, position=None):
    """Keep the actual conversion inputs separate from the configured stream rate."""
    configured, tag, rate, pitch, speed, output, mode, stored = sample
    residue = "" if position is None else f" rem={position % (128 << 16):06x}"
    return (
        f"MIX stopped {reason} step={step:016x} tag={int(tag)}"
        f" rate={rate:08x} pitch={pitch:08x} speed={speed:08x}"
        f" out={output:08x} cfg={configured:08x} mode={mode:08x} stored={stored:08x}{residue}"
    )


def route(mode, stored, rate):
    """Compare the entry snapshot to the returned rate, without claiming object identity."""
    if mode == 0:
        return "mode0"
    if mode == 1:
        return "mode1"
    return "stored" if stored == rate else "changed"


def install():
    import gdb

    image = Path(gdb.current_progspace().filename)
    if hashlib.sha256(image.read_bytes()).hexdigest() != SHA:
        raise RuntimeError("expected pinned Linux Godot 4.7.2")
    child = gdb.selected_inferior()
    if child.pid <= 0:
        raise RuntimeError("install the monitor after starti")
    deadline = time.monotonic() + 300
    pending = {}
    rates = {}
    playback = {}
    stats = Counter(skip_enter=0, skip_step=0)

    def reg(name):
        return int(gdb.parse_and_eval("$" + name))

    def number(address, size=8):
        return int.from_bytes(child.read_memory(address, size), "little")

    class Watch(gdb.Breakpoint):
        def stop(self):
            stats["stops"] += 1
            if stats["stops"] > MAX_STOPS or time.monotonic() >= deadline:
                raise RuntimeError("monitor limit")
            if gdb.selected_inferior() != child:
                raise RuntimeError("inferior changed")
            pc = reg("rip")
            if pc == SET_RATE:
                stats["set"] += 1
                rates[reg("rdi")] = reg("xmm0.v4_int32[0]") & 0xFFFFFFFF
                return False
            thread = gdb.selected_thread().global_num
            sp = reg("rsp")
            if pc == RATE:
                obj = reg("rdi")
                stream = number(obj + 0x608)
                key = thread, obj, sp + 8
                if key in pending or stream not in rates:
                    raise RuntimeError("unmatched rate call")
                # Snapshot both adjacent fields before the engine tests the mode.
                pair = number(stream + 0x248)
                pending[key] = rates[stream], number(stream) == GENERATOR, pair
                return False

            obj = reg("r15")
            if pc not in (ENTER, STEP):
                raise RuntimeError("unknown mix breakpoint")
            if number(obj) != PLAYBACK:
                stats["skip_enter" if pc == ENTER else "skip_step"] += 1
                return False
            key = thread, obj, sp
            if pc == ENTER:
                if key in playback or key not in pending:
                    raise RuntimeError("unmatched arithmetic entry")
                configured, tag, pair = pending.pop(key)
                playback[key] = (
                    configured,
                    tag,
                    reg("xmm0.v4_int32[0]") & 0xFFFFFFFF,
                    number(sp + 0x10, 4),
                    number(sp + 8, 4),
                    reg("ebx") & 0xFFFFFFFF,
                    pair & 0xFFFFFFFF,
                    pair >> 32,
                )
                return False
            if pc != STEP or key not in playback:
                raise RuntimeError("unmatched step")
            sample = playback.pop(key)
            configured, tag, rate, pitch, speed, output, mode, stored = sample
            step = reg("rdi") & ((1 << 64) - 1)
            if step >= 1 << 40:
                position = number(obj + 0x5C0)
                print(stopped("oversized", step, sample, position), flush=True)
                return True
            if (configured, pitch, speed, output) != (HZ16, ONE, ONE, HZ44):
                print(stopped("configuration", step, sample), flush=True)
                return True
            group = "matched" if tag else "other"
            if rate == HZ16 and step == 23777:
                pass
            elif rate == HZ44 and step == 65536:
                stats["output_" + group] += 1
            elif step == 0 and rate != HZ16:
                stats["zero_" + group] += 1
                if (rate & 0x7FFFFFFF) == 0:
                    stats["zero_rate_" + group] += 1
            else:
                print(stopped("unclassified", step, sample), flush=True)
                return True
            stats[route(mode, stored, rate) + "_" + group] += 1
            stats[group] += 1
            return False

    def finish(event):
        stats["pending"] = len(pending) + len(playback)
        print("MIX " + json.dumps(stats, sort_keys=True), flush=True)

    watches = []
    try:
        for pc in (SET_RATE, RATE, ENTER, STEP):
            watches.append(Watch(f"*{pc:#x}", type=gdb.BP_HARDWARE_BREAKPOINT))
    except Exception:
        for watch in watches:
            watch.delete()
        raise
    gdb.events.exited.connect(finish)
    return watches
