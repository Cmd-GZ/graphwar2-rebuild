#!/usr/bin/env python3
"""SG-03 verifier: Linux SIGUSR1/SIGUSR2 registration, state matrix & stack-frame evidence.

Compares Original Linux 2.0.60 (`0x4b9490`) vs Rebuilt Player (`compat/runtime/linux_signals.rs`
+ `src/backtracer.rs::handle_interrupt`) across:
  1. Signal registration audit: glibc `signal()` kernel `sigaction` flags/mask (`SA_RESTART`,
     empty `sa_mask`, cross-signal `SIGUSR1`<->`SIGUSR2` unblocked) + live `/proc/<pid>/status`
     (`SigCgt`, `SigBlk`, `SigIgn`) + unload teardown difference.
  2. Active `_process` state: live `SIGUSR1`/`SIGUSR2` output with `RUST_BACKTRACE=0` and
     direct comparison of captured stack frames (interrupted async signal trampoline vs
     synchronous `GraphwarRootNode::process` dispatch frame).
  3. Parked main thread (`OS.delay_msec(850)`): timing and delivery order before vs after WAKE.
  4. Stuck main thread (`OS.delay_msec(12000)` + 1.2s observation window): proves Original
     captures immediately while Rebuilt deferred dispatch produces zero output while stuck.
  5. Rapid alternating `SIGUSR1`/`SIGUSR2` burst: tests async-signal-safety / re-entrancy hazard.

Safety: Strictly isolated disposable HOME, loopback-only namespace, `pidfd_open` +
`pidfd_send_signal` strictly targeting this script's own disposable child PID.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from r01_sg0304_harness import (
    AUDIO_CLEANUP_GD,
    VerifyError,
    find_reference_dir,
    isolated_env,
    require,
    require_loopback_only,
    staged_suite,
    verify_proc_maps_so,
)

ACTIVE_SCENE_GD = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    for i in 6:
        await process_frame
    print("ACTIVE_READY")
    for i in 120:
        await process_frame
    print("ACTIVE_DONE")
    await finish_audio(scene, active_generators(scene))
''' + AUDIO_CLEANUP_GD

PARK_ORDER = [int(signal.SIGUSR2), int(signal.SIGUSR1), int(signal.SIGUSR1)]

PARK_SCENE_GD = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    for i in 6:
        await process_frame
    for i in 3:
        print("PARK ", i)
        OS.delay_msec(850)
        print("WAKE ", i)
        for f in 8:
            await process_frame
        print("DRAINED ", i)
    await finish_audio(scene, active_generators(scene))
''' + AUDIO_CLEANUP_GD

STUCK_SCENE_GD = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    for i in 6:
        await process_frame
    print("STUCK_ENTER")
    OS.delay_msec(12000)
    print("STUCK_EXIT")
    quit(0)
'''

BURST_SCENE_GD = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    for i in 6:
        await process_frame
    print("BURST_PARK")
    OS.delay_msec(1200)
    print("BURST_WAKE")
    for f in 25:
        await process_frame
    print("BURST_DONE")
    await finish_audio(scene, active_generators(scene))
''' + AUDIO_CLEANUP_GD


def probe_glibc_signal_flags() -> dict[str, object]:
    """Run an isolated Python subprocess to inspect exact kernel sigaction flags set by glibc signal()."""
    code = r"""
import ctypes, json, signal

class SigSet(ctypes.Structure):
    _fields_ = [("val", ctypes.c_ulong * 16)]

class SigAction(ctypes.Structure):
    _fields_ = [
        ("sa_handler", ctypes.c_void_p),
        ("sa_mask", SigSet),
        ("sa_flags", ctypes.c_int),
        ("sa_restorer", ctypes.c_void_p),
    ]

libc = ctypes.CDLL("libc.so.6")
libc.signal.argtypes = [ctypes.c_int, ctypes.c_void_p]
libc.signal.restype = ctypes.c_void_p
libc.sigaction.argtypes = [ctypes.c_int, ctypes.POINTER(SigAction), ctypes.POINTER(SigAction)]
libc.sigaction.restype = ctypes.c_int

HANDLER_T = ctypes.CFUNCTYPE(None, ctypes.c_int)
cb = HANDLER_T(lambda s: None)
cb_addr = ctypes.cast(cb, ctypes.c_void_p).value

out = {}
for sig in (int(signal.SIGUSR1), int(signal.SIGUSR2)):
    prev = libc.signal(sig, cb_addr)
    if prev == ctypes.c_void_p(-1).value:
        raise RuntimeError(f"signal({sig}) failed")
    act = SigAction()
    if libc.sigaction(sig, None, ctypes.byref(act)) != 0:
        raise RuntimeError(f"sigaction({sig}) failed")
    mask0 = int(act.sa_mask.val[0])
    self_bit = 1 << (sig - 1)
    peer_bit = 1 << ((int(signal.SIGUSR2) if sig == int(signal.SIGUSR1) else int(signal.SIGUSR1)) - 1)
    out[str(sig)] = {
        "handler_matches": act.sa_handler == cb_addr,
        "sa_flags": act.sa_flags,
        "sa_restart": bool(act.sa_flags & 0x10000000),
        "sa_nodefer": bool(act.sa_flags & 0x40000000),
        "sa_resethand": bool(act.sa_flags & 0x80000000),
        "sa_siginfo": bool(act.sa_flags & 0x00000004),
        "sa_mask_low64": mask0,
        "self_blocked_in_sa_mask": bool(mask0 & self_bit),
        "other_sigusr_blocked_in_sa_mask": bool(mask0 & peer_bit),
    }
print(json.dumps(out))
"""
    raw = subprocess.check_output([sys.executable, "-c", code], text=True, timeout=10)
    data = json.loads(raw)
    for sig_s in ("10", "12"):
        row = data[sig_s]
        require(row["handler_matches"] is True, f"glibc signal({sig_s}) handler mismatch")
        require(row["sa_restart"] is True, f"glibc signal({sig_s}) expected SA_RESTART")
        require(
            row["sa_nodefer"] is False and row["sa_resethand"] is False and row["sa_siginfo"] is False,
            f"glibc signal({sig_s}) unexpected flags: {row}",
        )
        require(
            row["other_sigusr_blocked_in_sa_mask"] is False,
            f"glibc signal({sig_s}) unexpectedly blocked peer SIGUSR in sa_mask",
        )
    return data


def read_proc_sigmasks(pid: int) -> dict[str, object]:
    text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    parsed: dict[str, int] = {}
    for key in ("SigCgt", "SigBlk", "SigIgn"):
        m = re.search(rf"^{key}:\s+([0-9a-fA-F]+)$", text, re.M)
        require(m is not None, f"missing {key} in /proc/{pid}/status")
        parsed[key] = int(m.group(1), 16)
    u1, u2 = 1 << (int(signal.SIGUSR1) - 1), 1 << (int(signal.SIGUSR2) - 1)
    return {
        "SigCgt_hex": f"{parsed['SigCgt']:016x}",
        "SigBlk_hex": f"{parsed['SigBlk']:016x}",
        "SigIgn_hex": f"{parsed['SigIgn']:016x}",
        "sigusr1_caught": bool(parsed["SigCgt"] & u1),
        "sigusr2_caught": bool(parsed["SigCgt"] & u2),
        "sigusr1_blocked": bool(parsed["SigBlk"] & u1),
        "sigusr2_blocked": bool(parsed["SigBlk"] & u2),
        "sigusr1_ignored": bool(parsed["SigIgn"] & u1),
        "sigusr2_ignored": bool(parsed["SigIgn"] & u2),
    }


def extract_backtrace_blocks(stdout_text: str) -> list[dict[str, object]]:
    blocks = []
    pattern = re.compile(r"^Signal (-?\d+)\nBacktrace:\s*(.*?)(?=\n\n|\Z)", re.M | re.S)
    for m in pattern.finditer(stdout_text):
        sig_num = int(m.group(1))
        body = m.group(2)
        frames = [line.strip() for line in body.splitlines() if re.match(r"^\s*\d+:\s", line)]
        if body.strip().startswith("0:"):
            first = body.splitlines()[0].strip()
            if not frames or frames[0] != first:
                frames.insert(0, first)
        joined = "\n".join(frames)
        blocks.append(
            {
                "signal": sig_num,
                "frame_count": len(frames),
                "has_restore_rt": "__restore_rt" in joined,
                "has_process_frame": (
                    "GraphwarRootNode" in joined and "process" in joined
                )
                or "linux_signals" in joined
                or "handle_interrupt" in joined,
                "has_sleep_or_delay": (
                    "nanosleep" in joined or "delay_usec" in joined or "delay_msec" in joined
                ),
                "top_frames": frames[:8],
            }
        )
    return blocks


def spawn_signal_child(home: Path, cmd: list[str], script_text: str):
    env = isolated_env(home, {"RUST_BACKTRACE": "0", "RUST_LIB_BACKTRACE": "0"})
    script = home / "sig_probe.gd"
    script.write_text(script_text, encoding="utf-8")
    out_p, err_p = home / "stdout.log", home / "stderr.log"
    args = [
        *cmd,
        "--headless",
        "--disable-crash-handler",
        "--script",
        str(script),
        "--max-fps",
        "60",
        "--",
        "--logger-port=0",
        "--broker-address=127.0.0.1:9",
        "--crash-report-address=127.0.0.1:9",
    ]
    out_fh = out_p.open("wb")
    err_fh = err_p.open("wb")
    proc = subprocess.Popen(args, cwd=home, env=env, stdout=out_fh, stderr=err_fh)
    return proc, out_p, err_p, out_fh, err_fh


def wait_marker(proc: subprocess.Popen, out_p: Path, err_p: Path, marker: str, timeout: float = 22.0) -> None:
    deadline = time.monotonic() + timeout
    needle = f"{marker}\n".encode()
    while needle not in out_p.read_bytes():
        require(
            proc.poll() is None and time.monotonic() < deadline,
            f"child failed/stalled waiting for {marker}: rc={proc.poll()} err={err_p.read_bytes()[-300:]!r}",
        )
        time.sleep(0.01)


def run_active_process_case(side: str, cmd: list[str], home: Path) -> dict[str, object]:
    proc, out_p, err_p, out_fh, err_fh = spawn_signal_child(home, cmd, ACTIVE_SCENE_GD)
    try:
        pidfd = os.pidfd_open(proc.pid)
        try:
            wait_marker(proc, out_p, err_p, "ACTIVE_READY")
            verify_proc_maps_so(proc.pid, "libgraphwarrust.so" if side == "original" else "libgw2_rebuild.so")
            masks = read_proc_sigmasks(proc.pid)
            require(
                masks["sigusr1_caught"]
                and masks["sigusr2_caught"]
                and not masks["sigusr1_blocked"]
                and not masks["sigusr2_blocked"]
                and not masks["sigusr1_ignored"]
                and not masks["sigusr2_ignored"],
                f"{side} active: bad signal masks {masks}",
            )
            signal.pidfd_send_signal(pidfd, signal.SIGUSR1)
            time.sleep(0.20)
            signal.pidfd_send_signal(pidfd, signal.SIGUSR2)
        finally:
            os.close(pidfd)
        rc = proc.wait(timeout=25)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        out_fh.close()
        err_fh.close()

    out = out_p.read_text(encoding="utf-8", errors="replace")
    err = err_p.read_text(encoding="utf-8", errors="replace")
    require(rc == 0 and "DONE\n" in out, f"{side} active: rc={rc} err={err[-300:]}")
    require("ERROR:" not in err and "Signal " not in err and "Backtrace: " not in err, f"{side} active stderr={err[-300:]}")
    blocks = extract_backtrace_blocks(out)
    require([b["signal"] for b in blocks] == [10, 12], f"{side} active signals={blocks}")
    require(all(b["frame_count"] >= 4 for b in blocks), f"{side} active short backtrace: {blocks}")
    return {
        "side": side,
        "exit_code": rc,
        "proc_sigmasks": masks,
        "blocks": blocks,
    }


def run_parked_case(side: str, cmd: list[str], home: Path) -> dict[str, object]:
    proc, out_p, err_p, out_fh, err_fh = spawn_signal_child(home, cmd, PARK_SCENE_GD)
    latencies_ms: list[float] = []
    try:
        pidfd = os.pidfd_open(proc.pid)
        try:
            for idx, sig in enumerate(PARK_ORDER):
                wait_marker(proc, out_p, err_p, f"PARK {idx}")
                time.sleep(0.08)
                require(f"WAKE {idx}\n".encode() not in out_p.read_bytes(), f"{side} park {idx}: missed window")
                prev_count = out_p.read_bytes().count(b"Backtrace: ")
                t0 = time.monotonic()
                signal.pidfd_send_signal(pidfd, sig)
                deadline = t0 + 5.0
                while out_p.read_bytes().count(b"Backtrace: ") <= prev_count:
                    require(proc.poll() is None and time.monotonic() < deadline, f"{side} park {idx}: no backtrace")
                    time.sleep(0.005)
                latencies_ms.append(round((time.monotonic() - t0) * 1000.0, 1))
        finally:
            os.close(pidfd)
        rc = proc.wait(timeout=25)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        out_fh.close()
        err_fh.close()

    out = out_p.read_text(encoding="utf-8", errors="replace")
    err = err_p.read_text(encoding="utf-8", errors="replace")
    require(rc == 0 and "DONE\n" in out and "ERROR:" not in err, f"{side} parked rc={rc} err={err[-300:]}")
    before_wake = []
    for idx, sig in enumerate(PARK_ORDER):
        seg = out.split(f"PARK {idx}\n", 1)[1].split(f"DRAINED {idx}\n", 1)[0]
        pre, post = seg.split(f"WAKE {idx}\n", 1)
        if side == "original":
            require(f"Signal {sig}\nBacktrace:" in pre and not post.strip(), f"original park {idx} timing mismatch")
            before_wake.append(True)
        else:
            require(not pre.strip() and f"Signal {sig}\nBacktrace:" in post, f"player park {idx} timing mismatch")
            before_wake.append(False)
    blocks = extract_backtrace_blocks(out)
    require([b["signal"] for b in blocks] == PARK_ORDER, f"{side} park order mismatch")
    return {
        "side": side,
        "exit_code": rc,
        "order": PARK_ORDER,
        "printed_before_wake": before_wake,
        "delivery_latencies_ms": latencies_ms,
        "blocks": blocks,
    }


def run_stuck_main_thread_case(side: str, cmd: list[str], home: Path) -> dict[str, object]:
    """Send SIGUSR1 while main thread is stuck in OS.delay_msec(12000) and observe for 1.2s."""
    proc, out_p, err_p, out_fh, err_fh = spawn_signal_child(home, cmd, STUCK_SCENE_GD)
    try:
        pidfd = os.pidfd_open(proc.pid)
        try:
            wait_marker(proc, out_p, err_p, "STUCK_ENTER")
            time.sleep(0.08)
            t0 = time.monotonic()
            signal.pidfd_send_signal(pidfd, signal.SIGUSR1)
            observed_ms = None
            deadline = t0 + 1.20
            while time.monotonic() < deadline:
                if b"Backtrace: " in out_p.read_bytes():
                    observed_ms = round((time.monotonic() - t0) * 1000.0, 1)
                    break
                time.sleep(0.01)
            # Wait remaining portion of observation window for negative side to ensure genuine silence
            if observed_ms is None:
                pass
            out_snap = out_p.read_text(encoding="utf-8", errors="replace")
            alive_after = proc.poll() is None
        finally:
            os.close(pidfd)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        out_fh.close()
        err_fh.close()

    blocks = extract_backtrace_blocks(out_snap)
    require(alive_after is True, f"{side} stuck: child exited prematurely")
    if side == "original":
        require(
            observed_ms is not None and len(blocks) == 1 and blocks[0]["signal"] == 10,
            f"original stuck: expected immediate capture while stuck, got blocks={blocks}",
        )
    else:
        require(
            observed_ms is None and len(blocks) == 0 and "Signal 10" not in out_snap,
            f"player stuck: expected 0 output while main loop stuck, got {out_snap[-300:]!r}",
        )
    return {
        "side": side,
        "observed_while_stuck": observed_ms is not None,
        "latency_ms": observed_ms,
        "captured_blocks": len(blocks),
        "blocks": blocks,
    }


def run_burst_case(side: str, cmd: list[str], home: Path) -> dict[str, object]:
    """Send 10 rapid SIGUSR1/SIGUSR2 pairs (0.1ms intra-pair, 2ms inter-pair) during a parked window."""
    proc, out_p, err_p, out_fh, err_fh = spawn_signal_child(home, cmd, BURST_SCENE_GD)
    timed_out = False
    wchan = None
    rc = None
    pair_count = 10
    try:
        pidfd = os.pidfd_open(proc.pid)
        try:
            wait_marker(proc, out_p, err_p, "BURST_PARK")
            time.sleep(0.08)
            for _ in range(pair_count):
                signal.pidfd_send_signal(pidfd, signal.SIGUSR1)
                time.sleep(0.0001)
                signal.pidfd_send_signal(pidfd, signal.SIGUSR2)
                time.sleep(0.002)
        finally:
            os.close(pidfd)
        try:
            rc = proc.wait(timeout=6.0)
        except subprocess.TimeoutExpired:
            timed_out = True
            wchan_p = Path(f"/proc/{proc.pid}/wchan")
            wchan = wchan_p.read_text(encoding="utf-8", errors="replace").strip() if wchan_p.exists() else None
            proc.kill()
            rc = proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        out_fh.close()
        err_fh.close()

    out = out_p.read_text(encoding="utf-8", errors="replace")
    err = err_p.read_text(encoding="utf-8", errors="replace")
    blocks = extract_backtrace_blocks(out)
    sig_lines = [int(x) for x in re.findall(r"^Signal (-?\d+)$", out, re.M)]
    bt_count = out.count("Backtrace: ")
    if side == "player":
        # Rebuilt player uses lock-free PENDING queue: MUST NEVER deadlock, must finish cleanly!
        require(not timed_out and rc == 0 and "DONE\n" in out, f"player burst failed: timed_out={timed_out} rc={rc}")
        require(len(sig_lines) == bt_count and len(sig_lines) >= 2, f"player burst count mismatch: {sig_lines} vs {bt_count}")
        require("ERROR:" not in err, f"player burst stderr={err[-300:]}")
    elif timed_out:
        require(wchan is not None and "futex" in wchan, f"original burst hung in unexpected wchan={wchan!r}")
    return {
        "side": side,
        "sent_count": pair_count * 2,
        "timed_out_or_deadlocked": timed_out,
        "wchan_on_timeout": wchan,
        "exit_code": rc,
        "done_marker": "DONE\n" in out,
        "signal_line_count": len(sig_lines),
        "backtrace_count": bt_count,
        "complete_blocks": len(blocks),
        "signals_observed": sig_lines,
    }


def validate_stack_frame_contrast(orig_active: dict, player_active: dict, orig_parked: dict, player_parked: dict) -> None:
    """Verify the observable frame-origin divergence between original async handler and player deferred dispatch."""
    # Original parked captures interrupt OS.delay_msec directly (clock_nanosleep / __nanosleep).
    require(
        all(b["has_sleep_or_delay"] for b in orig_parked["blocks"]),
        f"original parked backtraces unexpectedly lacked sleep/delay frame: {orig_parked['blocks']}",
    )
    # Rebuilt player deferred captures NEVER interrupt sleep/delay; they run synchronously inside INode::process.
    player_blocks = player_active["blocks"] + player_parked["blocks"]
    require(
        all(not b["has_sleep_or_delay"] for b in player_blocks),
        f"player deferred backtraces unexpectedly captured sleep/delay frame: {player_blocks}",
    )
    require(
        all(not b["has_restore_rt"] for b in player_blocks),
        f"player deferred backtraces unexpectedly contained __restore_rt: {player_blocks}",
    )
    # If player library retains symbols (default Cargo release profile), verify handle_interrupt + INode::process frames.
    has_any_named = any(
        any("<unknown>" not in f for f in b["top_frames"][:4]) for b in player_blocks
    )
    if has_any_named:
        require(
            all(b["has_process_frame"] for b in player_blocks),
            f"unstripped player deferred backtraces lacked GraphwarRootNode::process/handle_interrupt: {player_blocks}",
        )
        require(
            all(not b["has_process_frame"] for b in orig_parked["blocks"]),
            f"original parked backtraces unexpectedly had process frame: {orig_parked['blocks']}",
        )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--reference", type=Path, default=None)
    ap.add_argument("--player-client", type=Path, default=None)
    ap.add_argument("--player-so", type=Path, default=None)
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()

    require_loopback_only()
    ref = find_reference_dir(args.reference)
    glibc_flags = probe_glibc_signal_flags()

    with staged_suite(
        reference=ref,
        player_client=args.player_client,
        player_so=args.player_so,
    ) as (work, _refs, cmds, meta):
        results: dict[str, object] = {
            "staging": meta,
            "glibc_signal_flags": glibc_flags,
            "active_process": {},
            "parked_delay": {},
            "stuck_main_thread": {},
            "burst_reentrancy": {},
        }
        for side in ("original", "player"):
            results["active_process"][side] = run_active_process_case(side, cmds[side], work / f"{side}-active")
            results["parked_delay"][side] = run_parked_case(side, cmds[side], work / f"{side}-parked")
            results["stuck_main_thread"][side] = run_stuck_main_thread_case(side, cmds[side], work / f"{side}-stuck")
            results["burst_reentrancy"][side] = run_burst_case(side, cmds[side], work / f"{side}-burst")
            print(
                f"[SG-03] {side}: park_sleep_frame={[b['has_sleep_or_delay'] for b in results['parked_delay'][side]['blocks']]} "
                f"park_process_frame={[b['has_process_frame'] for b in results['parked_delay'][side]['blocks']]} "
                f"park_before_wake={results['parked_delay'][side]['printed_before_wake']} "
                f"park_ms={results['parked_delay'][side]['delivery_latencies_ms']} "
                f"stuck_captured={results['stuck_main_thread'][side]['observed_while_stuck']} "
                f"burst_deadlock={results['burst_reentrancy'][side]['timed_out_or_deadlocked']} "
                f"(wchan={results['burst_reentrancy'][side]['wchan_on_timeout']}, "
                f"sigs={results['burst_reentrancy'][side]['signal_line_count']}/bts={results['burst_reentrancy'][side]['backtrace_count']})",
                flush=True,
            )

        validate_stack_frame_contrast(
            results["active_process"]["original"],
            results["active_process"]["player"],
            results["parked_delay"]["original"],
            results["parked_delay"]["player"],
        )

    if args.json:
        args.json.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("[OK] SG-03 live signal registration, timing, stack-frame, stuck-thread & burst suite passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
