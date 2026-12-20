#!/usr/bin/env python3
"""Live ID-counter and object-lifecycle ledger for Linux 2.0.60 and rebuilt Graphwar II.

Runs both binaries inside an isolated loopback-only network namespace using
Godot 4.7.2, hooks all ten process-wide GraphwarIdMaker counter sites plus
object/subscription lifecycle boundaries and loopback TCP wire frames via Frida,
verifies counter conservation per phase, and supports uninstrumented replay-only
controls to rule out observer perturbation.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from id_lifetime_analysis import (
    CATEGORIES,
    analyze_trace,
    check_ledger_file,
    compare_summaries,
    parse_wire_frame,
    print_summary,
    read_replays_in_home,
    sanitize_ledger_row,
    sha256_file,
)
from id_lifetime_templates import DRIVER_GDSCRIPT, make_frida_source

REPO_ROOT = Path(__file__).resolve().parents[2]
GAME_DIR = REPO_ROOT / ".reference/game"
GODOT_BIN = REPO_ROOT / ".reference/godot/Godot_v4.7.2-stable_linux.x86_64"
DEFAULT_CLIENT = REPO_ROOT / "client"

ORIG_FILES = {
    "Graphwar.pck": "24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a",
    "libgraphwarrust.so": "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
}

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
            "Run via `boost_run`."
        )


def resolve_rebuilt_config(so_path: Path) -> dict:
    """Resolve symbol addresses and caller ranges directly from libgw2_rebuild.so .symtab."""
    data = so_path.read_bytes()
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
    get_unique_id_rva = None
    hooks: dict[str, int] = {}
    caller_ranges: list[dict] = []
    backend_sub_entries: list[dict] = []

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
        st_name, st_info, _st_other, _st_shndx, st_value, st_size = struct.unpack_from(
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

        # Direct callers of get_unique_id
        if "15GraphwarBackend18subscribe_to_event" in name and "NCNv" in name:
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
        elif "31GraphwarServerConnectionHandler4tick" in name and "closure" not in name and "NC" not in name:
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
        elif name.endswith("21GraphwarEffectManager14add_new_effect"):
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

    if counter_rva is None or get_unique_id_rva is None:
        raise RuntimeError(f"Could not find get_unique_id/CURRENT_ID in {so_path}")

    return {
        "lib_name": so_path.name,
        "counter_rva": counter_rva,
        "get_unique_id_rva": get_unique_id_rva,
        "hooks": hooks,
        "caller_ranges": caller_ranges,
        "backend_sub_entries": backend_sub_entries,
    }


_STAGE_LOCK = threading.Lock()


def _atomic_copy(src: Path, dst: Path) -> None:
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def stage_target(
    target: str, work_dir: Path, client_dir: Path, shared_orig_stage: Path | None = None
) -> tuple[list[str], dict, dict]:
    """Return (argv_prefix, meta, hook_cfg) for original or rebuilt target."""
    if target == "original":
        stage = shared_orig_stage if shared_orig_stage is not None else (work_dir / "stage_orig")
        with _STAGE_LOCK:
            stage.mkdir(parents=True, exist_ok=True)
            engine = stage / "Graphwar.x86_64"
            if not engine.is_file():
                _atomic_copy(GODOT_BIN, engine)
            hashes = {"godot": sha256_file(GODOT_BIN)}
            for fname, want in ORIG_FILES.items():
                dst = stage / fname
                if not dst.is_file():
                    _atomic_copy(GAME_DIR / fname, dst)
                got = sha256_file(dst)
                if got != want:
                    raise RuntimeError(f"SHA-256 mismatch for {fname}: got {got}, want {want}")
                hashes[fname] = got
        argv = [str(engine), "--main-pack", str(stage / "Graphwar.pck")]
        return argv, {"target": "original", "version": "Linux 2.0.60", "hashes": hashes}, ORIG_CONFIG

    if target == "rebuilt":
        so = client_dir / "libgw2_rebuild.so"
        if not so.is_file():
            raise RuntimeError(f"Missing rebuilt library: {so}")
        cfg = resolve_rebuilt_config(so)
        hashes = {
            "godot": sha256_file(GODOT_BIN),
            "libgw2_rebuild.so": sha256_file(so),
            "main.tscn": sha256_file(client_dir / "scenes/main.tscn"),
        }
        argv = [str(GODOT_BIN), "--path", str(client_dir.resolve())]
        return argv, {"target": "rebuilt", "version": "gw2-rebuild", "hashes": hashes}, cfg

    raise ValueError(f"Unknown target: {target}")


def make_isolated_env(
    home_dir: Path,
    driver_cfg: dict,
    seed_campaign_save: str | None,
    seed_replay: Path | None = None,
) -> dict[str, str]:
    home_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("DATA", "CONFIG", "CACHE", "RUNTIME"):
        (home_dir / sub).mkdir(parents=True, exist_ok=True)
    app_names = (
        "Graphwar",
        "Graphwar II",
        "Graphwar II — Client Rebuild",
        "gw2-rebuild",
        "Graphwar II (Rebuild)",
    )
    if seed_campaign_save is not None:
        for app_name in app_names:
            udir = home_dir / "DATA" / "godot" / "app_userdata" / app_name
            udir.mkdir(parents=True, exist_ok=True)
            (udir / "campaign.save").write_text(seed_campaign_save, encoding="utf-8")
    if seed_replay is not None:
        for app_name in app_names:
            rdir = home_dir / "DATA" / "godot" / "app_userdata" / app_name / "replays"
            rdir.mkdir(parents=True, exist_ok=True)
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
    quit_after: int = 30000,
    home_suffix: str | None = None,
    shared_orig_stage: Path | None = None,
) -> dict:
    argv_prefix, meta, hook_cfg = stage_target(target, work_dir, client_dir, shared_orig_stage=shared_orig_stage)
    script_path = work_dir / "driver.gd"
    script_path.write_text(DRIVER_GDSCRIPT, encoding="utf-8")
    home_dir = work_dir / (home_suffix or f"home_{target}")
    env = make_isolated_env(home_dir, driver_cfg, seed_campaign_save, seed_replay)

    argv = [
        *argv_prefix,
        "--headless",
        "--max-fps",
        str(max_fps),
        "--quit-after",
        str(quit_after),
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
        "detach_reason": detach_reason,
        "script_errors": script_errors,
        "stdout": stdout_text,
        "replays": replays,
        "trace": flushed,
    }
    if flushed is not None:
        result["analysis"] = analyze_trace(flushed)
    return result


LEDGER_DEFAULT = REPO_ROOT / "re/fixtures/id_lifetime_ledger.jsonl"
FROZEN_REPLAY = REPO_ROOT / ".reference/replays/gw2-replays-snapshot/replays/1782763999"
SEED_A = "00112233445566778899aabbccddeeff"
SEED_B = "aabbccddeeff00112233445566778899"
SEED_C = "0102030405060708090a0b0c0d0e0f10"
CHACHA_PIN = "deadbeefcafebabe0123456789abcdef0123456789abcdefdeadbeefcafebabe"
# Alternative ChaCha seed that rotates Match 1 first turn to Bot 232 on rebuilt under SEED_B
# (because rebuilt's PlayerManager HashMap carries a different RandomState k0 index than original).
CHACHA_PIN_REBUILT_BOT1 = "0000000000000000000000000000000000000000000000000000000000000001"


def run_two_process_pair(
    target: str,
    sub_dir: Path,
    client_dir: Path,
    use_frida: bool,
    timeout_s: int = 90,
    shared_orig_stage: Path | None = None,
    *,
    turn_mode: str = "seq",
    soldiers: int = 2,
    pin_hash: str = "",
    pin_chacha: str = "",
) -> dict[str, dict]:
    sub_dir.mkdir(parents=True, exist_ok=True)
    stage_dir = shared_orig_stage if shared_orig_stage is not None else (sub_dir / "stage_orig")
    ip_file = sub_dir / "host_ip.txt"
    host_cfg = {
        "scenario": "restart_proc",
        "matches": 1,
        "turn_mode": turn_mode,
        "soldiers": soldiers,
        "add_bot": False,
        "wait_remote_players": 1,
        "write_ip_file": str(ip_file),
        "action": "exit_immediately",
        "play_wait_frames": 90,
    }
    remote_cfg = {
        "scenario": "remote_client",
        "read_ip_file": str(ip_file),
        "play_wait_frames": 25,
        "disconnect_midmatch": True,
    }
    box: dict[str, dict] = {}
    errors: list[tuple[str, BaseException]] = []

    def worker(role_name: str, rcfg: dict) -> None:
        role_dir = sub_dir / role_name
        role_dir.mkdir(parents=True, exist_ok=True)
        try:
            box[role_name] = run_single_process(
                target,
                rcfg,
                role_dir,
                client_dir,
                use_frida=use_frida,
                pin_hash=pin_hash,
                pin_chacha=pin_chacha,
                timeout_s=timeout_s,
                home_suffix=f"home_{target}_{role_name}",
                shared_orig_stage=stage_dir,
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


def run_full_suite(out_dir: Path, client_dir: Path, ledger_path: Path | None) -> list[dict]:
    ensure_loopback_only()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    shared_orig_stage = out_dir / "work" / "_shared_stage_orig"
    rows: list[dict] = []
    manifest_lines: list[str] = []

    def record(group: str, run_id: str, round_idx: int, target: str, role: str, res: dict) -> None:
        raw_path = raw_dir / f"{run_id}_{target}_{role}.json"
        raw_path.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        digest = sha256_file(raw_path)
        manifest_lines.append(f"{digest}  raw/{raw_path.name}")
        row = sanitize_ledger_row(group, run_id, round_idx, target, role, res)
        rows.append(row)
        status = (
            f"done={row['saw_done']} cons={row['conservation_ok']} phase_cons={row['phase_conservation_ok']} final={row['counter_final']}"
            if row["instrumented"]
            else f"done={row['saw_done']} replays={len(row['replays'])}"
        )
        print(f"[{group}] {run_id} ({target}/{role}): {status}", flush=True)
        if not row["saw_done"]:
            raise RuntimeError(f"Run failed: {run_id} ({target}/{role})")
        if row["instrumented"] and not row["conservation_ok"]:
            raise RuntimeError(f"Conservation check failed: {run_id} ({target}/{role})")

    def run_pair(
        group: str,
        run_id: str,
        round_idx: int,
        driver_cfg: dict,
        *,
        use_frida: bool = True,
        pin_hash: str = "",
        pin_chacha: str = "",
        seed_campaign_save: str | None = None,
        seed_replay: Path | None = None,
        timeout_s: int = 180,
    ) -> dict[str, dict]:
        pair_res = {}
        for tgt in ("original", "rebuilt"):
            wdir = out_dir / "work" / f"{run_id}_{tgt}"
            wdir.mkdir(parents=True, exist_ok=True)
            res = run_single_process(
                tgt,
                driver_cfg,
                wdir,
                client_dir,
                use_frida=use_frida,
                pin_hash=pin_hash,
                pin_chacha=pin_chacha,
                timeout_s=timeout_s,
                seed_campaign_save=seed_campaign_save,
                seed_replay=seed_replay,
                shared_orig_stage=shared_orig_stage,
            )
            pair_res[tgt] = res
            record(group, run_id, round_idx, tgt, "single", res)
            shutil.rmtree(wdir, ignore_errors=True)
        return pair_res

    for rnd in (1, 2):
        for m in (1, 2, 3):
            run_pair(
                "G1_restart_proc",
                f"g1_r{rnd}_m{m}",
                rnd,
                {
                    "scenario": "restart_proc",
                    "matches": 1,
                    "turn_mode": "seq",
                    "soldiers": 2,
                    "bot_tier": 3,
                    "tt_presses": 2,
                    "action": "exit_immediately",
                    "play_wait_frames": 5,
                },
                timeout_s=60,
            )

    for rnd in (1, 2):
        run_pair(
            "G2_same_room_rematch",
            f"g2_rematch_r{rnd}",
            rnd,
            {
                "scenario": "same_room_rematch",
                "matches": 3,
                "turn_mode": "sim",
                "soldiers": 1,
                "bot_tier": 0,
                "auto_aim": True,
                "fire_interval_frames": 15,
            },
            timeout_s=300,
        )

    p_skip = run_pair(
        "G2b_same_room_skip",
        "g2b_skip_r1",
        1,
        {"scenario": "same_room_skip", "matches": 3, "turn_mode": "sim", "soldiers": 2, "bot_tier": 0},
        pin_hash=SEED_A,
        pin_chacha=CHACHA_PIN,
        timeout_s=60,
    )
    assert compare_summaries(p_skip["original"], p_skip["rebuilt"])["first_diff"] is None

    p_roster = run_pair(
        "G2b_same_room_roster_edit",
        "g2b_roster_r1",
        1,
        {"scenario": "same_room_roster_edit", "matches": 1, "turn_mode": "sim", "soldiers": 2, "bot_tier": 0},
        pin_hash=SEED_A,
        pin_chacha=CHACHA_PIN,
        timeout_s=60,
    )
    assert compare_summaries(p_roster["original"], p_roster["rebuilt"])["first_diff"] is None

    for rnd in (1, 2):
        run_pair(
            "G3a_exit_recreate_after_end",
            f"g3a_after_end_r{rnd}",
            rnd,
            {
                "scenario": "exit_recreate_after_end",
                "matches": 3,
                "turn_mode": "sim",
                "soldiers": 1,
                "bot_tier": 0,
                "auto_aim": True,
                "fire_interval_frames": 15,
            },
            timeout_s=300,
        )

    for rnd in (1, 2):
        run_pair(
            "G3b_exit_recreate_midmatch",
            f"g3b_midmatch_r{rnd}",
            rnd,
            {
                "scenario": "exit_recreate_midmatch",
                "matches": 3,
                "turn_mode": "seq",
                "soldiers": 2,
                "bot_tier": 3,
                "tt_presses": 2,
                "play_wait_frames": 5,
            },
            timeout_s=90,
        )

    base_mid = {
        "scenario": "exit_recreate_midmatch",
        "matches": 2,
        "turn_mode": "seq",
        "soldiers": 2,
        "bot_tier": 3,
        "tt_presses": 2,
        "play_wait_frames": 5,
    }
    p_a = run_pair("G4a_pin_seedA_0shot_450", "g4a_seedA_0shot", 1, base_mid, pin_hash=SEED_A, pin_chacha=CHACHA_PIN, timeout_s=60)
    assert compare_summaries(p_a["original"], p_a["rebuilt"])["first_diff"] is None

    p_c = run_pair("G4b_pin_seedC_0shot_446", "g4b_seedC_0shot", 1, base_mid, pin_hash=SEED_C, pin_chacha=CHACHA_PIN, timeout_s=60)
    assert compare_summaries(p_c["original"], p_c["rebuilt"])["first_diff"] is None

    p_b0 = run_pair("G4c_pin_seedB_0shot_450", "g4c_seedB_0shot", 1, base_mid, pin_hash=SEED_B, pin_chacha=CHACHA_PIN, timeout_s=60)
    assert compare_summaries(p_b0["original"], p_b0["rebuilt"])["first_diff"] is None

    for tgt, chacha_seed in (("original", CHACHA_PIN), ("rebuilt", CHACHA_PIN_REBUILT_BOT1)):
        w_b1 = out_dir / "work" / f"g4c_seedB_1shot_{tgt}"
        w_b1.mkdir(parents=True, exist_ok=True)
        res_b1 = run_single_process(
            tgt,
            dict(base_mid, play_wait_frames=720),
            w_b1,
            client_dir,
            use_frida=True,
            pin_hash=SEED_B,
            pin_chacha=chacha_seed,
            timeout_s=120,
            shared_orig_stage=shared_orig_stage,
        )
        record("G4c_pin_seedB_1shot_451", "g4c_seedB_1shot_bot3", 1, tgt, "single", res_b1)
        shutil.rmtree(w_b1, ignore_errors=True)

    mid_sim_1shot = {
        "scenario": "exit_recreate_midmatch",
        "matches": 2,
        "turn_mode": "sim",
        "soldiers": 2,
        "bot_tier": 0,
        "fire_once_before_exit": True,
        "play_wait_frames": 240,
    }
    p_1t = run_pair("G4c_paired_1turn_exit", "g4c_paired_1turn", 1, mid_sim_1shot, pin_hash=SEED_A, pin_chacha=CHACHA_PIN, timeout_s=90)
    assert compare_summaries(p_1t["original"], p_1t["rebuilt"])["first_diff"] is None

    for rnd in (1, 2):
        p_ab = run_pair(
            "G4d_ablation_exit_setup",
            f"g4d_setup_exit_r{rnd}",
            rnd,
            {"scenario": "exit_setup_before_start", "matches": 3, "turn_mode": "seq", "soldiers": 2, "bot_tier": 0},
            timeout_s=60,
        )
        assert compare_summaries(p_ab["original"], p_ab["rebuilt"])["first_diff"] is None

    for rnd in (1, 2):
        run_pair(
            "G5_campaign_consecutive",
            f"g5_campaign_r{rnd}",
            rnd,
            {"scenario": "campaign_consecutive", "matches": 3, "level_key": "level_7", "action": "play_to_end"},
            seed_campaign_save="level_20",
            timeout_s=120,
        )

    for rnd in (1, 2):
        p_rp = run_pair(
            "G6_replay_playback",
            f"g6_replay_r{rnd}",
            rnd,
            {"scenario": "replay_playback", "matches": 3},
            seed_replay=FROZEN_REPLAY,
            timeout_s=60,
        )
        assert compare_summaries(p_rp["original"], p_rp["rebuilt"])["first_diff"] is None

    for rnd in (1, 2):
        for tgt in ("original", "rebuilt"):
            g7_dir = out_dir / "work" / f"g7_r{rnd}_{tgt}"
            box = run_two_process_pair(
                tgt,
                g7_dir,
                client_dir,
                use_frida=True,
                timeout_s=90,
                shared_orig_stage=shared_orig_stage,
            )
            record("G7_two_process_remote", f"g7_remote_r{rnd}", rnd, tgt, "host", box["host"])
            record("G7_two_process_remote", f"g7_remote_r{rnd}", rnd, tgt, "remote", box["remote"])
            shutil.rmtree(g7_dir, ignore_errors=True)

    for rnd in (1, 2):
        run_pair(
            "G8_uninstrumented_midmatch",
            f"g8_nofrida_mid_r{rnd}",
            rnd,
            {
                "scenario": "exit_recreate_midmatch",
                "matches": 3,
                "turn_mode": "seq",
                "soldiers": 2,
                "bot_tier": 3,
                "tt_presses": 2,
                "play_wait_frames": 5,
            },
            use_frida=False,
            timeout_s=90,
        )
        run_pair(
            "G8_uninstrumented_campaign",
            f"g8_nofrida_camp_r{rnd}",
            rnd,
            {"scenario": "campaign_consecutive", "matches": 3, "level_key": "level_7", "action": "play_to_end"},
            use_frida=False,
            seed_campaign_save="level_20",
            timeout_s=120,
        )
    run_pair(
        "G8_uninstrumented_rematch",
        "g8_nofrida_rematch_r1",
        1,
        {
            "scenario": "same_room_rematch",
            "matches": 3,
            "turn_mode": "sim",
            "soldiers": 1,
            "bot_tier": 0,
            "auto_aim": True,
            "fire_interval_frames": 15,
        },
        use_frida=False,
        timeout_s=300,
    )

    shutil.rmtree(out_dir / "work", ignore_errors=True)
    sums_path = out_dir / "SHA256SUMS"
    sums_path.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    print(f"\nWrote {len(manifest_lines)} raw trace digests to {sums_path}")

    if ledger_path is not None:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        ledger_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n",
            encoding="utf-8",
        )
        print(f"Wrote {len(rows)} ledger rows to {ledger_path} (sha256={sha256_file(ledger_path)})")
        check_ledger_file(ledger_path)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", action="store_true", help="Run full dual-binary experiment matrix and write ledger")
    parser.add_argument("--check", action="store_true", help="Verify committed id_lifetime_ledger.jsonl invariants offline")
    parser.add_argument("--live-smoke", action="store_true", help="Run fast Seed A (450) vs Seed C (446) live dual-binary check")
    parser.add_argument("--ledger", type=Path, default=LEDGER_DEFAULT)
    parser.add_argument("--target", choices=("original", "rebuilt", "both"), default="both")
    parser.add_argument(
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
        default="exit_recreate_midmatch",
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
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    if args.check:
        check_ledger_file(args.ledger)
        return

    ensure_loopback_only()
    boost_work = Path(os.environ.get("BOOST_WORK", REPO_ROOT / ".agent-work/boost-id"))
    run_base = boost_work / "run"
    run_base.mkdir(parents=True, exist_ok=True)

    if args.live_smoke:
        smoke_dir = args.out or (run_base / "live_smoke")
        smoke_dir.mkdir(parents=True, exist_ok=True)
        shared_orig_stage = smoke_dir / "_shared_stage_orig"
        base_mid = {
            "scenario": "exit_recreate_midmatch",
            "matches": 2,
            "turn_mode": "seq",
            "soldiers": 2,
            "bot_tier": 3,
            "tt_presses": 2,
            "play_wait_frames": 5,
        }
        try:
            for label, seed, want_m2 in (
                ("SeedA_450", SEED_A, [450, 451, 453, 454]),
                ("SeedC_446", SEED_C, [446, 447, 449, 450]),
            ):
                res_pair = {}
                for tgt in ("original", "rebuilt"):
                    w = smoke_dir / f"{label}_{tgt}"
                    w.mkdir(parents=True, exist_ok=True)
                    res_pair[tgt] = run_single_process(
                        tgt,
                        base_mid,
                        w,
                        args.client,
                        use_frida=True,
                        pin_hash=seed,
                        pin_chacha=CHACHA_PIN,
                        timeout_s=60,
                        shared_orig_stage=shared_orig_stage,
                    )
                    assert res_pair[tgt]["saw_done"], (label, tgt)
                    assert not res_pair[tgt]["script_errors"], (label, tgt, res_pair[tgt]["script_errors"])
                    a = res_pair[tgt]["analysis"]
                    assert a["conservation_ok"], (label, tgt)
                    assert a["per_server"]["server#2"]["soldiers"] == want_m2, (label, tgt, a["per_server"]["server#2"])
                cmp_res = compare_summaries(res_pair["original"], res_pair["rebuilt"])
                assert cmp_res["first_diff"] is None, (label, cmp_res)
                print(f"live-smoke {label}: original == rebuilt (soldiers_m2={want_m2}, first_diff=None)")
        finally:
            if args.out is None:
                shutil.rmtree(smoke_dir, ignore_errors=True)
        return

    if args.suite:
        suite_dir = args.out or (run_base / "suite_final")
        run_full_suite(suite_dir, args.client, args.ledger)
        return

    work_dir = Path(tempfile.mkdtemp(dir=run_base, prefix=f"probe-{args.scenario}-"))

    driver_cfg = {
        "scenario": args.scenario,
        "matches": args.matches,
        "turn_mode": args.turn_mode,
        "soldiers": args.soldiers,
        "bot_tier": args.bot_tier,
        "tt_presses": args.tt_presses,
        "play_wait_frames": args.play_wait_frames,
        "fire_once_before_exit": args.fire_once_before_exit,
        "fire_interval_frames": args.fire_interval_frames,
        "auto_aim": args.auto_aim,
        "level_key": args.level_key,
    }

    targets = ["original", "rebuilt"] if args.target == "both" else [args.target]
    results = {}
    if args.scenario == "two_process_remote":
        for tgt in targets:
            sub_dir = work_dir / f"remote_{tgt}"
            box = run_two_process_pair(
                tgt,
                sub_dir,
                args.client,
                use_frida=not args.no_frida,
                timeout_s=args.timeout,
                turn_mode=args.turn_mode,
                soldiers=args.soldiers,
                pin_hash=args.pin_hash,
                pin_chacha=args.pin_chacha,
            )
            results[tgt] = box
            print_summary(f"{tgt}/host", box["host"])
            print_summary(f"{tgt}/remote", box["remote"])
    else:
        for tgt in targets:
            res = run_single_process(
                tgt,
                driver_cfg,
                work_dir,
                args.client,
                use_frida=not args.no_frida,
                pin_hash=args.pin_hash,
                pin_chacha=args.pin_chacha,
                timeout_s=args.timeout,
                seed_campaign_save=args.seed_campaign_save,
                seed_replay=args.seed_replay,
            )
            results[tgt] = res
            print_summary(tgt, res)

    if "original" in results and "rebuilt" in results and not args.no_frida and args.scenario != "two_process_remote":
        cmp_res = compare_summaries(results["original"], results["rebuilt"])
        print("\n=== COMPARISON (original vs rebuilt) ===")
        print(json.dumps(cmp_res, indent=2, ensure_ascii=False))
        results["comparison"] = cmp_res

    out_path = args.out or (work_dir / "result.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved full trace to: {out_path} (sha256={sha256_file(out_path)})")


if __name__ == "__main__":
    main()
