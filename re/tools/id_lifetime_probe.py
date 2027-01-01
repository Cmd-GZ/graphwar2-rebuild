#!/usr/bin/env python3
"""Live ID-counter and object-lifecycle ledger for Linux 2.0.60 and rebuilt Graphwar II.

Runs both binaries inside an isolated loopback-only network namespace using
Godot 4.7.2, hooks all ten process-wide GraphwarIdMaker counter sites plus
object/subscription lifecycle boundaries and loopback TCP wire frames via Frida,
verifies counter conservation per phase, and supports uninstrumented replay-only
controls. A matching ID ledger alone does not establish gameplay parity.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import re
import struct
import subprocess
import tempfile
import threading
import time

from godot_pair import GODOT as GODOT_BIN, pair
from id_lifetime_analysis import (
    analyze_trace, compare_summaries, print_summary, read_replays_in_home, require, sanitize_ledger_row, sha256_file,
)
from id_lifetime_cases import CHACHA_PIN, HOST, MID, REMOTE, SEED_A, SEED_C, TARGETS, matrix
from id_lifetime_evidence import (
    ARCHIVE_SHA, GODOT_SHA, REPLAY_SHA, check_ledger_file, check_raw, expected_hashes, validate_result, validate_rows,
)
from id_lifetime_templates import DRIVER_GDSCRIPT, make_frida_source

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CLIENT = REPO_ROOT / "client"

# Linux 2.0.60 libgraphwarrust.so RVA layout (verified against id_maker_oracle.py).
ORIG_CONFIG = {
    "lib_name": "libgraphwarrust.so",
    "counter_rva": 0x9C10C0,
    # Each entry hooks the instruction immediately AFTER `lock xadd`, where `reg`
    # holds the thread-local `before` value returned atomically to that thread.
    "alloc_sites": [
        {"cat": "event_sub", "xadd": 0x3D4E15, "after": 0x3D4E1D, "reg": "rsi"},
        {"cat": "tcp_accept", "xadd": 0x45B0F0, "after": 0x45B0F8, "reg": "rbx"},
        {"cat": "target", "xadd": 0x46F389, "after": 0x46F391, "reg": "rbx"},
        {"cat": "start_sync_conn", "xadd": 0x46F6A6, "after": 0x46F6AE, "reg": "rbp"},
        {"cat": "effect_explosion", "xadd": 0x472930, "after": 0x472939, "reg": "r12"},
        {"cat": "effect_hit", "xadd": 0x472D9F, "after": 0x472DA8, "reg": "r15"},
        {"cat": "player", "xadd": 0x473A54, "after": 0x473A5C, "reg": "rbx"},
        {"cat": "soldier", "xadd": 0x474B55, "after": 0x474B5D, "reg": "rbx"},
        {"cat": "effect_remove_death", "xadd": 0x476C8F, "after": 0x476C98, "reg": "r14"},
        {"cat": "backend_sub", "xadd": 0x514B59, "after": 0x514B61, "reg": "rax"},
    ],
    "hooks": {
        "backend_sub_enter": 0x514B40,
        "event_sub_enter": 0x3D38F0,
        "server_thread": 0x4500C0,
        "client_new": 0x517690,
        "recorder_new": 0x3D5260,
        "resubscribe": 0x514D80,
        "stop_client": 0x5147F0,
        "stop_server": 0x514860,
        "remove_all_players": 0x4737A0,
        "start_game": 0x46F690,
        "tick": 0x519840,
        "execute_results": 0x472470,
        "soldier_entity_removed_cb": 0x455720,
        "gsm_entity_removed_cb": 0x477AE0,
    },
    # Known backend::subscribe_to_event caller ranges in Linux 2.0.60 (ptr_slots 0x9bb030).
    "backend_callers": [
        {"name": "GraphwarPlayScreenControl", "start": 0x3DC7F0, "end": 0x3DCC00},
        {"name": "EntityDrawer", "start": 0x4B4130, "end": 0x4B4800},
        {"name": "GraphwarPlane", "start": 0x4B7A70, "end": 0x4B7F00},
        {"name": "GraphwarAudioControl", "start": 0x4BF550, "end": 0x4BFC80},
        {"name": "GraphwarSetupControl", "start": 0x4CF670, "end": 0x4D0E00},
        {"name": "EffectDrawer", "start": 0x4E25B0, "end": 0x4E2A00},
    ],
}


def ensure_loopback_only() -> None:
    ifaces = {name for _, name in socket.if_nameindex()}
    if ifaces != {"lo"}:
        raise SystemExit(
            f"Refusing to run outside loopback-only network namespace (interfaces={sorted(ifaces)}). "
            "Use a private network namespace with only lo enabled."
        )


def effect_type_arg(inputs: set[str]) -> int:
    """Identify the integer argument slot from the Linux debug entry's saved inputs."""
    # A pair of f64s used XMM0/1. A position passed indirectly takes RSI.
    pair = {"xmm0", "xmm1", "sil", "edx"}
    indirect = {"rsi", "dl", "ecx"}
    found = inputs & (pair | indirect)
    require(found in (pair, indirect), f"Unknown add_new_effect entry registers: {sorted(found)}")
    return 2 if found == indirect else 1


def effect_entry_inputs(code: bytes) -> set[str]:
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64

    saves = set()
    for ins in Cs(CS_ARCH_X86, CS_MODE_64).disasm(code, 0):
        if ins.mnemonic == "call":
            return saves
        if ins.mnemonic in ("mov", "movsd"):
            saves.add(ins.op_str.rsplit(", ", 1)[-1])
    raise ValueError("No ID allocation call in add_new_effect")


def _is_tcp_accept_caller(name: str) -> bool:
    """Recognize direct v0 methods. The crate disambiguator itself can contain NC."""
    return name.startswith("_RNvM") and re.search(
        r"31GraphwarServerConnectionHandler(?:4tick|14add_connection)"
        r"(?:B[0-9A-Za-z]*_)?(?:\.llvm\.[0-9]+)?\Z",
        name,
    ) is not None


def resolve_rebuilt_config(so_path: Path, *, wire_only: bool = False) -> dict:
    """Resolve symbol addresses and caller ranges directly from libgw2_rebuild.so .symtab."""
    data = so_path.read_bytes()
    require(data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\x3e\x00",
            f"Expected a Linux x86-64 debug library: {so_path}")
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    secs = [
        struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * e_shentsize)
        for i in range(e_shnum)
    ]
    shstr_off = secs[e_shstrndx][4]

    def shname(idx: int) -> str:
        end = data.index(b"\0", shstr_off + idx)
        return data[shstr_off + idx : end].decode("utf-8", "replace")

    by_name = {shname(s[0]): s for s in secs}
    sym = by_name[".symtab"]
    strtab_off = by_name[".strtab"][4]
    count = sym[5] // sym[9]

    counter_rva = None
    effect_arg = None
    get_unique_id_rva = None
    hooks: dict[str, int] = {}
    caller_ranges: list[dict] = []
    backend_sub_entries: list[dict] = []
    backend_callers: list[dict] = []

    def classify_backend_mono(name: str) -> str:
        for tag in (
            "EffectDrawer",
            "GraphwarPlane",
            "GraphwarSetupControl",
            "EntityDrawer",
            "GraphwarAudioControl",
            "GraphwarPlayScreenControl",
            "PlaneEvents",
        ):
            if tag in name:
                return tag
        return name[-48:]

    for i in range(count):
        st_name, st_info, _st_other, st_shndx, st_value, st_size = struct.unpack_from(
            "<IBBHQQ", data, sym[4] + i * sym[9]
        )
        if st_name == 0 or st_value == 0:
            continue
        stype = st_info & 0xF
        if stype not in (1, 2):
            continue
        end = data.index(b"\0", strtab_off + st_name)
        name = data[strtab_off + st_name : end].decode("utf-8", "replace")
        if "11gw2_rebuild" not in name:
            continue

        if "13get_unique_id10CURRENT_ID" in name:
            counter_rva = st_value
            continue
        if name.endswith("15GraphwarIdMaker13get_unique_id"):
            get_unique_id_rva = st_value
            continue
        if stype != 2 or "drop_glue" in name:
            continue

        # A boxed callback erases the owner's type at the common backend entry.
        # In debug builds the audio and effect helpers can be distinct stack frames.
        if (name.endswith(("8IControl5ready", "25GraphwarPlayScreenControl3new",
                           "20GraphwarAudioControl19subscribe_to_events"))
                or name.startswith("_RINv") and "12EffectDrawer9subscribe" in name):
            caller = classify_backend_mono(name)
            if caller in {row["name"] for row in ORIG_CONFIG["backend_callers"]}:
                backend_callers.append({"start": st_value, "end": st_value + st_size, "name": caller})

        # Direct callers of get_unique_id
        if name.endswith("15GraphwarBackend18subscribe_to_event"):
            hooks["backend_sub_enter"] = st_value
            caller_ranges.append({"cat": "backend_sub", "start": st_value, "end": st_value + st_size})
        elif "15GraphwarBackend18subscribe_to_event" in name and "NCNv" in name:
            caller_tag = classify_backend_mono(name)
            caller_ranges.append(
                {"cat": "backend_sub", "start": st_value, "end": st_value + st_size, "tag": caller_tag}
            )
            backend_sub_entries.append({"addr": st_value, "tag": caller_tag})
        elif name.endswith("20GraphwarEventHandler18subscribe_to_event"):
            caller_ranges.append(
                {"cat": "event_sub", "start": st_value, "end": st_value + st_size, "tag": "EventHandler"}
            )
            hooks["event_sub_enter"] = st_value
        elif _is_tcp_accept_caller(name):
            caller_ranges.append(
                {"cat": "tcp_accept", "start": st_value, "end": st_value + st_size, "tag": "ServerConn"}
            )
        elif name.endswith("21GraphwarTargetManager14add_new_target"):
            caller_ranges.append(
                {"cat": "target", "start": st_value, "end": st_value + st_size, "tag": "TargetMgr"}
            )
        elif name.endswith("24GraphwarGameStateManager10start_game"):
            caller_ranges.append(
                {"cat": "start_sync_conn", "start": st_value, "end": st_value + st_size, "tag": "GSM::start_game"}
            )
            hooks["start_game"] = st_value
        elif not wire_only and name.endswith("21GraphwarEffectManager14add_new_effect"):
            require("add_new_effect" not in hooks, "Multiple add_new_effect entries")
            section = secs[st_shndx]
            offset = section[4] + st_value - section[3]
            effect_arg = effect_type_arg(effect_entry_inputs(data[offset:offset + st_size]))
            caller_ranges.append(
                {"cat": "effect_dispatch", "start": st_value, "end": st_value + st_size, "tag": "EffectMgr"}
            )
            hooks["add_new_effect"] = st_value
        elif name.endswith("21GraphwarPlayerManager14add_new_player"):
            caller_ranges.append(
                {"cat": "player", "start": st_value, "end": st_value + st_size, "tag": "PlayerMgr"}
            )
        elif name.endswith("22GraphwarSoldierManager15add_new_soldier"):
            caller_ranges.append(
                {"cat": "soldier", "start": st_value, "end": st_value + st_size, "tag": "SoldierMgr"}
            )
        # Lifecycle hooks
        elif name.endswith("20graphwar_game_server18game_server_thread"):
            hooks["server_thread"] = st_value
        elif name.endswith("19GraphwarTickHandler4tick"):
            hooks["tick"] = st_value
        elif name.endswith("18GraphwarGameClient3new"):
            hooks["client_new"] = st_value
        elif name.endswith("18GraphwarGameClient19start_game_recorder"):
            hooks["recorder_new"] = st_value
        elif name.endswith("15GraphwarBackend21resubscribe_to_events"):
            hooks["resubscribe"] = st_value
        elif name.endswith("15GraphwarBackend11stop_client"):
            hooks["stop_client"] = st_value
        elif name.endswith("15GraphwarBackend11stop_server"):
            hooks["stop_server"] = st_value
        elif name.endswith("24GraphwarGameStateManager18remove_all_players"):
            hooks["remove_all_players"] = st_value
        elif name.endswith("24GraphwarGameStateManager15execute_results"):
            hooks["execute_results"] = st_value
            caller_ranges.append(
                {"cat": "_ctx_execute_results", "start": st_value, "end": st_value + st_size, "tag": "execute_results"}
            )
        elif name.endswith("24GraphwarGameStateManager27handle_entity_removed_event"):
            hooks["gsm_entity_removed_cb"] = st_value
            caller_ranges.append(
                {"cat": "_ctx_gsm_removed", "start": st_value, "end": st_value + st_size, "tag": "gsm_removed"}
            )
        elif name.endswith("22GraphwarSoldierManager27handle_entity_removed_event"):
            hooks["soldier_entity_removed_cb"] = st_value

    if wire_only:
        # The release build inlines ID allocation. Only the simulation thread
        # entry is needed for the opening-packet test.
        require("server_thread" in hooks, f"Missing local server entry in {so_path}")
        return {"lib_name": so_path.name, "hooks": hooks, "wire_only": True}
    if counter_rva is None or get_unique_id_rva is None:
        raise RuntimeError(f"Could not find get_unique_id/CURRENT_ID in {so_path}")

    needed = (set(ORIG_CONFIG["hooks"]) - {"backend_sub_enter", "tick"}) | {"add_new_effect"}
    if "backend_sub_enter" in hooks:
        require(not backend_sub_entries, "Mixed backend subscription ABIs")
        require({r["name"] for r in backend_callers} == {r["name"] for r in ORIG_CONFIG["backend_callers"]},
                f"Missing backend callers: {backend_callers}")
    require(needed <= hooks.keys() and ("backend_sub_enter" in hooks or backend_sub_entries),
            f"Missing required debug hooks {needed - hooks.keys()} or backend subscriptions")
    require(effect_arg is not None, "Missing effect argument location")
    return {
        "lib_name": so_path.name,
        "counter_rva": counter_rva,
        "get_unique_id_rva": get_unique_id_rva,
        "effect_type_arg": effect_arg,
        "hooks": hooks,
        "caller_ranges": caller_ranges,
        "backend_sub_entries": backend_sub_entries,
        "backend_callers": backend_callers,
    }


def stage_target(target: str, client_dir: Path, stage: Path, use_frida: bool, wire_only: bool) -> tuple[list[str], dict, dict]:
    """Use the same private deployment for every process. Hash the files actually launched."""
    if target == "original":
        engine = stage / "Graphwar.x86_64"
        hashes = expected_hashes(target, "")
        for name, want in hashes.items():
            path = engine if name == "godot" else stage / name
            require(sha256_file(path) == want, f"wrong digest for {path}")
        argv = [str(engine), "--main-pack", str(stage / "Graphwar.pck")]
        return argv, {"target": target, "version": "Linux 2.0.60", "hashes": hashes}, dict(ORIG_CONFIG, wire_only=wire_only)
    require(target == "rebuilt", f"unknown target {target}")
    so = client_dir / "libgw2_rebuild.so"
    hashes = expected_hashes(target, sha256_file(so))
    require(sha256_file(GODOT_BIN) == GODOT_SHA, "wrong Godot binary")
    require(sha256_file(client_dir / "scenes/main.tscn") == hashes["main.tscn"], "wrong main scene")
    cfg = resolve_rebuilt_config(so, wire_only=wire_only) if use_frida else {}
    argv = [str(GODOT_BIN), "--path", str(client_dir.resolve())]
    return argv, {"target": target, "version": "gw2-rebuild", "hashes": hashes}, cfg


def make_isolated_env(
    home_dir: Path,
    target: str,
    driver_cfg: dict,
    seed_campaign_save: str | None,
    seed_replay: Path | None = None,
) -> dict[str, str]:
    home_dir.mkdir(mode=0o700)
    for sub in ("DATA", "CONFIG", "CACHE", "RUNTIME"):
        (home_dir / sub).mkdir(mode=0o700)
    app = "Graphwar" if target == "original" else "Graphwar II — Client Rebuild"
    root = home_dir / "DATA" / "godot" / "app_userdata" / app
    if seed_campaign_save is not None:
        root.mkdir(parents=True)
        (root / "campaign.save").write_text(seed_campaign_save, encoding="utf-8")
    if seed_replay is not None:
        rdir = root / "replays"
        rdir.mkdir(parents=True)
        shutil.copy2(seed_replay, rdir / seed_replay.name)
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(home_dir),
            "XDG_DATA_HOME": str(home_dir / "DATA"),
            "XDG_CONFIG_HOME": str(home_dir / "CONFIG"),
            "XDG_CACHE_HOME": str(home_dir / "CACHE"),
            "XDG_RUNTIME_DIR": str(home_dir / "RUNTIME"),
            "GODOT_SILENCE_ROOT_WARNING": "1",
            "GW2_BROKER_ADDR": "off",
            "GW2_ID_CFG": json.dumps(driver_cfg),
        }
    )
    return env


def run_single_process(
    target: str,
    driver_cfg: dict,
    work_dir: Path,
    client_dir: Path,
    use_frida: bool = True,
    pin_hash: str = "",
    pin_chacha: str = "",
    timeout_s: int = 120,
    seed_campaign_save: str | None = None,
    seed_replay: Path | None = None,
    max_fps: int = 60,
    *,
    stage: Path,
    wire_only: bool = False,
    registration_sites: dict[str, int] | None = None,
    bot_test: tuple[int, tuple[str, ...]] | None = None,
    trace_ticks: bool = False,
) -> dict:
    ensure_loopback_only()
    require(not trace_ticks or use_frida, "clock observations require tracing")
    if bot_test is not None:
        entry, inputs = bot_test
        require(pin_hash and pin_chacha and entry > 0 and inputs and
                all(re.fullmatch("[0-9a-f]{64}", x) for x in inputs), "expected room and search inputs")
    for pin, size in ((pin_hash, 32), (pin_chacha, 64)):
        require(not pin or (use_frida and len(pin) == size and re.fullmatch("[0-9a-f]+", pin)),
                f"test input requires a traced run and {size} lowercase hex digits")
    argv_prefix, meta, hook_cfg = stage_target(target, client_dir, stage, use_frida, wire_only)
    script_path = work_dir / "driver.gd"
    with script_path.open("x", encoding="utf-8") as f:
        f.write(DRIVER_GDSCRIPT)
    home_dir = work_dir / "home"
    env = make_isolated_env(home_dir, target, driver_cfg, seed_campaign_save, seed_replay)

    argv = [
        *argv_prefix,
        "--headless",
        "--max-fps",
        str(max_fps),
        "--quit-after",
        str(max_fps * timeout_s),
        "--script",
        str(script_path),
        "--",
        "--broker-address=127.0.0.1:9",
        "--crash-report-address=127.0.0.1:9",
    ]

    if not use_frida:
        t_start = time.monotonic()
        proc = subprocess.run(
            argv,
            cwd=work_dir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout_s,
            encoding="utf-8",
            errors="replace",
        )
        elapsed = time.monotonic() - t_start
        replays = read_replays_in_home(home_dir)
        return {
            "meta": meta,
            "driver_cfg": driver_cfg,
            "argv": argv,
            "instrumented": False,
            "returncode": proc.returncode,
            "elapsed_s": round(elapsed, 3),
            "stdout": proc.stdout,
            "replays": replays,
            "seed_campaign_save": seed_campaign_save,
        }

    import frida

    dev = frida.get_local_device()
    if registration_sites:
        hook_cfg = dict(hook_cfg, registration_sites=registration_sites)
    if bot_test is not None:
        hook_cfg = dict(hook_cfg, bot_test=dict(entry=entry, inputs=inputs))
    if trace_ticks:
        require({"tick", "execute_results"} <= hook_cfg["hooks"].keys(), "missing turn clock hooks")
        hook_cfg = dict(hook_cfg, trace_ticks=True)
    src = make_frida_source(target, hook_cfg, pin_hash, pin_chacha)

    # Spawn with Frida; capture stdio via Frida's stdio='pipe' so we also have full Godot output.
    t_start = time.monotonic()
    stdout_chunks: list[str] = []
    detached_evt = threading.Event()
    detach_reason: list[str] = []

    def on_output(pid_out, fd, data):
        if pid_out == pid_box[0]:
            stdout_chunks.append(data.decode("utf-8", errors="replace"))

    pid_box: list[int | None] = [None]
    session = None
    script_errors: list[str] = []
    flushed = None
    saw_done = False
    forced_stop = False

    dev.on("output", on_output)
    try:
        pid = dev.spawn(argv, env=env, cwd=str(work_dir), stdio="pipe")
        pid_box[0] = pid
        session = dev.attach(pid)

        def on_detached(reason, crash):
            detach_reason.append(f"{reason}:{crash}")
            detached_evt.set()

        session.on("detached", on_detached)
        script = session.create_script(src, runtime="v8")

        done_evt = threading.Event()
        pushed_trace: list[dict | None] = [None]
        pushed_done: list[bool] = [False]

        def on_msg(message, _data):
            if message.get("type") == "error":
                script_errors.append(message.get("stack") or message.get("description") or str(message))
            elif message.get("type") == "send":
                payload = message.get("payload")
                if isinstance(payload, dict) and payload.get("kind") == "final_trace":
                    pushed_trace[0] = payload.get("trace")
                    pushed_done[0] = bool(payload.get("done"))
                    done_evt.set()

        script.on("message", on_msg)
        script.load()
        dev.resume(pid)

        # Wait until Frida synchronously pushes final_trace at scenario_done, process detaches, or timeout.
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and not detached_evt.is_set() and not done_evt.is_set():
            time.sleep(0.02)

        if done_evt.is_set():
            flushed = pushed_trace[0]
            saw_done = pushed_done[0]
            detached_evt.wait(timeout=3.0)
        else:
            joined = "".join(stdout_chunks)
            if "PHASE_MARK scenario_done" in joined:
                saw_done = True
            if pushed_trace[0] is not None:
                flushed = pushed_trace[0]
                saw_done = saw_done or pushed_done[0]
            elif not detached_evt.is_set():
                try:
                    flushed = script.exports_sync.flush()
                except Exception as exc:
                    script_errors.append(f"flush_at_timeout: {exc}")
    finally:
        if pid_box[0] is not None and not detached_evt.is_set():
            forced_stop = True
            try:
                dev.kill(pid_box[0])
            except Exception:
                pass
            detached_evt.wait(timeout=2.0)
        if session is not None:
            try:
                session.detach()
            except Exception:
                pass
        try:
            dev.off("output", on_output)
        except Exception:
            pass

    elapsed = time.monotonic() - t_start
    stdout_text = "".join(stdout_chunks)
    replays = read_replays_in_home(home_dir)

    result = {
        "meta": meta,
        "driver_cfg": driver_cfg,
        "argv": argv,
        "instrumented": True,
        "pin_hash": pin_hash,
        "pin_chacha": pin_chacha,
        "seed_campaign_save": seed_campaign_save,
        "elapsed_s": round(elapsed, 3),
        "saw_done": saw_done,
        "forced_stop": forced_stop,
        "detach_reason": detach_reason,
        "script_errors": script_errors,
        "stdout": stdout_text,
        "replays": replays,
        "trace": flushed,
    }
    if flushed is not None and not wire_only:
        result["analysis"] = analyze_trace(flushed)
    return result


LEDGER_DEFAULT = REPO_ROOT / "re/fixtures/id_lifetime_ledger.jsonl"
FROZEN_REPLAY = REPO_ROOT / ".reference/replays/gw2-replays-snapshot/replays/1782763999"


def run_two_process_pair(
    target: str,
    sub_dir: Path,
    client_dir: Path,
    use_frida: bool,
    timeout_s: int = 90,
    *,
    stage: Path,
    turn_mode: str = "seq",
    soldiers: int = 2,
    pin_hash: str = "",
    pin_chacha: str = "",
) -> dict[str, dict]:
    sub_dir.mkdir()
    ip_file = sub_dir / "host_ip.txt"
    host_cfg = dict(HOST, turn_mode=turn_mode, soldiers=soldiers, write_ip_file=str(ip_file))
    remote_cfg = dict(REMOTE, read_ip_file=str(ip_file))
    box: dict[str, dict] = {}
    errors: list[tuple[str, BaseException]] = []

    def worker(role_name: str, rcfg: dict) -> None:
        role_dir = sub_dir / role_name
        try:
            role_dir.mkdir()
            box[role_name] = run_single_process(
                target,
                rcfg,
                role_dir,
                client_dir,
                use_frida=use_frida,
                pin_hash=pin_hash,
                pin_chacha=pin_chacha,
                timeout_s=timeout_s,
                stage=stage,
            )
        except BaseException as exc:
            errors.append((role_name, exc))

    t1 = threading.Thread(target=worker, args=("host", host_cfg))
    t2 = threading.Thread(target=worker, args=("remote", remote_cfg))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    if errors:
        role_name, exc = errors[0]
        raise RuntimeError(f"two_process_remote worker {role_name!r} failed: {exc}") from exc
    return box


def write_new(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as out:
        out.write(text)


def new_run(out: Path | None, label: str) -> Path:
    if out is not None:
        out = out.absolute()
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        return out
    parent = Path(os.environ.get("BOOST_WORK", REPO_ROOT / ".agent-work/boost-id")).absolute() / "run"
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=label + "-", dir=parent))


def run_full_suite(out_dir: Path, client_dir: Path, stage: Path) -> None:
    """Retain raw observations, never reuse or remove a previous experiment."""
    require(sha256_file(FROZEN_REPLAY) == REPLAY_SHA, "wrong frozen replay")
    rows = []
    manifest = []
    for case in matrix():
        for target in TARGETS:
            with tempfile.TemporaryDirectory(dir=stage) as tmp:
                work = Path(tmp)
                if case.roles == ("single",):
                    res = run_single_process(
                        target, case.config, work, client_dir, case.traced, pin_hash=case.pin,
                        pin_chacha=CHACHA_PIN if case.pin else "", timeout_s=case.timeout,
                        seed_campaign_save=case.campaign, stage=stage,
                        seed_replay=FROZEN_REPLAY if case.config["scenario"] == "replay_playback" else None,
                    )
                    results = {"single": res}
                else:
                    results = run_two_process_pair(target, work / "two", client_dir, True, stage=stage)
                for role, result in results.items():
                    name = f"raw/{case.run_id}_{target}_{role}.json"
                    path = out_dir / name
                    write_new(path, json.dumps(result, ensure_ascii=False))
                    manifest.append(f"{sha256_file(path)}  {name}")
                    validate_result(result)
                    row = sanitize_ledger_row(case.group, case.run_id, case.rnd, target, role, result)
                    rows.append(row)
                    print(f"[{len(rows)}/68] {name} final={row['counter_final']} replays={len(row['replays'])}",
                          flush=True)
    write_new(out_dir / "SHA256SUMS", "\n".join(manifest) + "\n")
    validate_rows(rows, archived=False)
    ledger = out_dir / LEDGER_DEFAULT.name
    write_new(ledger, "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows))
    report = check_raw(out_dir, ledger, archived=False)
    write_new(out_dir / "comparison.json", json.dumps(report, indent=2, ensure_ascii=False) + "\n")


def run_smoke(stage: Path, client: Path, out: Path | None) -> None:
    for label, seed in (("A", SEED_A), ("C", SEED_C)):
        runs = {}
        for target in TARGETS:
            work = stage / f"{label}_{target}"
            work.mkdir()
            res = run_single_process(target, MID, work, client, pin_hash=seed, pin_chacha=CHACHA_PIN, stage=stage)
            if out:
                write_new(out / f"{label}_{target}.json", json.dumps(res, ensure_ascii=False))
            validate_result(res)
            runs[target] = res
            servers = res["analysis"]["per_server"]
            before, after = servers["server#1"], servers["server#2"]
            first = before["entity_removed_cb_order"][0]
            extra = 4 if first == "gsm" else 0
            require(not before["effect_hit"] and not before["effect_explosion"] and
                    len(before["effect_remove_death"]) == extra and
                    after["soldiers"][0] == before["soldiers"][0] + 216 + extra,
                    f"{target}: unexpected idle-room ID progression")
            if target == "original":
                require(extra == (4 if seed == SEED_A else 0), "unexpected original removal order")
            print(f"{label} {target}: {first} first, room 2 soldiers={after['soldiers']}")
        cmp = compare_summaries(runs["original"], runs["rebuilt"])
        print(f"{label} comparison: {json.dumps(cmp, ensure_ascii=False)}")
        require(not cmp["input_diffs"], f"{label}: different inputs")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--suite", action="store_true", help="Run a new matrix. --out must be a new directory.")
    mode.add_argument("--check", action="store_true", help="Verify the archived summary offline")
    mode.add_argument("--check-raw", type=Path, metavar="DIR", help="Recompute a full suite from raw/ and SHA256SUMS")
    mode.add_argument("--live-smoke", action="store_true", help="Check A/C ID accounting and report other differences")
    parser.add_argument("--ledger", type=Path, help="Read-only input for --check or --check-raw")
    parser.add_argument("--target", choices=("original", "rebuilt", "both"), default="both")
    mode.add_argument(
        "--scenario",
        choices=(
            "restart_proc",
            "same_room_rematch",
            "same_room_skip",
            "same_room_roster_edit",
            "exit_recreate_after_end",
            "exit_recreate_midmatch",
            "exit_setup_before_start",
            "campaign_consecutive",
            "replay_playback",
            "two_process_remote",
        ),
    )
    parser.add_argument("--matches", type=int, default=3)
    parser.add_argument("--turn-mode", choices=("seq", "sim"), default="seq")
    parser.add_argument("--soldiers", type=int, default=2)
    parser.add_argument("--bot-tier", type=int, default=3)
    parser.add_argument("--tt-presses", type=int, default=0)
    parser.add_argument("--play-wait-frames", type=int, default=15)
    parser.add_argument("--fire-once-before-exit", action="store_true")
    parser.add_argument("--fire-interval-frames", type=int, default=45)
    parser.add_argument("--auto-aim", action="store_true")
    parser.add_argument("--level-key", default="level_7")
    parser.add_argument("--seed-campaign-save", default=None)
    parser.add_argument("--seed-replay", type=Path, default=None)
    parser.add_argument("--pin-hash", default="")
    parser.add_argument("--pin-chacha", default="")
    parser.add_argument("--no-frida", action="store_true")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--client", type=Path, default=DEFAULT_CLIENT)
    parser.add_argument("--out", type=Path, help="New directory for --suite/--live-smoke, new file for --scenario")
    args = parser.parse_args()

    if args.ledger and not (args.check or args.check_raw):
        parser.error("--ledger is read-only. Use --out with a new directory to save a suite.")
    if args.check or args.check_raw:
        if args.out:
            parser.error("offline checks do not write outputs")
        if args.check:
            check_ledger_file(args.ledger or LEDGER_DEFAULT)
        else:
            candidate = args.check_raw / LEDGER_DEFAULT.name
            ledger = args.ledger or (candidate if candidate.exists() else LEDGER_DEFAULT)
            check_raw(args.check_raw, ledger, archived=sha256_file(ledger) == ARCHIVE_SHA)
        return

    ensure_loopback_only()
    if args.suite or args.live_smoke:
        if args.no_frida or args.pin_hash or args.pin_chacha or args.target != "both":
            parser.error("suite and smoke inputs are fixed, use --scenario for custom runs")
        out = new_run(args.out, "suite") if args.suite or args.out else None
        if out:
            print(f"Outputs: {out}", flush=True)
        with pair(args.client, snapshot_client=True) as (stage, _, rebuilt):
            if args.suite:
                run_full_suite(out, rebuilt[-1], stage)
            else:
                run_smoke(stage, rebuilt[-1], out)
        return

    args.scenario = args.scenario or "exit_recreate_midmatch"
    if args.matches < 1 or args.timeout < 1:
        parser.error("--matches and --timeout must be positive")
    if args.no_frida and (args.pin_hash or args.pin_chacha):
        parser.error("uninstrumented controls cannot set test inputs")
    cfg = dict(
        scenario=args.scenario, matches=args.matches, turn_mode=args.turn_mode, soldiers=args.soldiers,
        bot_tier=args.bot_tier, tt_presses=args.tt_presses, play_wait_frames=args.play_wait_frames,
        fire_once_before_exit=args.fire_once_before_exit, fire_interval_frames=args.fire_interval_frames,
        auto_aim=args.auto_aim, level_key=args.level_key,
    )
    targets = TARGETS if args.target == "both" else (args.target,)
    out = args.out or (new_run(None, "probe") / "result.json")
    require(not out.exists() and not out.is_symlink(), f"Output already exists: {out}")
    results = {}
    with pair(args.client, snapshot_client="rebuilt" in targets) as (stage, _, rebuilt):
        opts = dict(stage=stage, client_dir=rebuilt[-1], use_frida=not args.no_frida,
                    pin_hash=args.pin_hash, pin_chacha=args.pin_chacha, timeout_s=args.timeout)
        for tgt in targets:
            work = stage / f"run_{tgt}"
            if args.scenario == "two_process_remote":
                results[tgt] = run_two_process_pair(
                    tgt, work, turn_mode=args.turn_mode, soldiers=args.soldiers, **opts)
            else:
                work.mkdir()
                results[tgt] = {"single": run_single_process(
                    tgt, cfg, work, seed_campaign_save=args.seed_campaign_save,
                    seed_replay=args.seed_replay, **opts)}
    for tgt, roles in results.items():
        for role, res in roles.items():
            print_summary(f"{tgt}/{role}", res)
    if len(targets) == 2 and not args.no_frida:
        results["comparison"] = {
            k: compare_summaries(v, results["rebuilt"][k]) for k, v in results["original"].items()
        }
        print(json.dumps(results["comparison"], indent=2, ensure_ascii=False))
    if args.scenario != "two_process_remote":
        for tgt in targets:
            results[tgt] = results[tgt]["single"]
    write_new(out, json.dumps(results, indent=2, ensure_ascii=False))
    print(f"Saved full trace to {out} (sha256={sha256_file(out)})")
    for tgt in targets:
        runs = results[tgt].values() if args.scenario == "two_process_remote" else [results[tgt]]
        for res in runs:
            validate_result(res)


if __name__ == "__main__":
    main()
