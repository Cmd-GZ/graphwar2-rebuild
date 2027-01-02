#!/usr/bin/env python3
"""R02/G07 Pillar 2: Bot worker thread exit, handle drop & GDExtension unload audit.

Provides three reproducible, python -O-safe verification modes:
  --check-originals  Audit all 5 original 2.0.60 binaries (Linux, Windows, Android,
                     macOS x86_64, macOS arm64) for Option<ThreadData> drop order
                     (JoinHandle detach before Receiver::drop, never join), empty
                     ffi_deinitialize_layer (no on_stage_deinit wait), and stop_client
                     ordering, plus audit rebuilt src/ and compat/runtime/ hooks.
  --live-dlclose     Compile a temporary cdylib directly including the repo's real
                     compat/runtime/bot_workers.rs and run 4 deterministic paired
                     OS-thread dlopen/dlclose experiments in isolated subprocesses:
                       1) protected_early_stop   (retire + is_closing + shutdown join)
                       2) protected_no_early_stop (retire + shutdown join, no early stop)
                       3) unprotected_without_wait (detach + no shutdown -> unmap SIGSEGV)
                       4) unprotected_tls_pinned  (detach + TLS dtor -> PRESENT + dangling)
  --negative         Run static binary tamper & live-harness negative controls.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
import tempfile

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from replay_clock_disasm import Elf
import win_names

ORIGINAL_PINS = {
    "linux": (
        "game/libgraphwarrust.so",
        "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
    ),
    "windows": (
        "steam/history/3066842/5762858361338556007/graphwarrust.dll",
        "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
    ),
    "android": (
        "steam/android-2.0.60/libgraphwarrust.so",
        "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
    ),
    "macos_x86_64": (
        "macos/libgraphwarrust-x86_64.dylib",
        "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
    ),
    "macos_arm64": (
        "macos/libgraphwarrust-arm64.dylib",
        "a3569009a5f1aea6eaecd37d41633d8aaa8659779828967d46103243fb33ed31",
    ),
}

ENV = dict(os.environ, LC_ALL="C")


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def resolve_ref_dir(override: Path | None = None) -> Path:
    if override is not None:
        return override.resolve(strict=True)
    for key in ("GW2_REFERENCE_DIR", "GW2_REFERENCE"):
        val = os.environ.get(key)
        if val and Path(val).is_dir():
            return Path(val).resolve()
    local = REPO_ROOT / ".reference"
    if local.is_dir():
        return local
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except (OSError, subprocess.CalledProcessError):
        pass
    return local


def file_sha256(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 1. Five-platform original binary audit (ThreadData drop + ffi_deinitialize_layer)
# ---------------------------------------------------------------------------

def _rip_target_x86(ins) -> int | None:
    m = re.search(r"rip ([+-]) (0x[0-9a-f]+)", ins.op_str)
    if not m:
        return None
    disp = int(m.group(2), 16) * (1 if m.group(1) == "+" else -1)
    return ins.address + ins.size + disp


def audit_linux_original(path: Path) -> dict:
    elf = Elf(path)
    frames = dict(elf.fde_table())

    # 1) drop_in_place<BotData> / Option<ThreadData> at 0x480820
    drop_va = 0x480820
    drop_insns = list(elf.dis(drop_va, frames[drop_va] - drop_va))
    detach_pos = rx_pos = None
    for idx, ins in enumerate(drop_insns):
        if ins.mnemonic == "call":
            slot = _rip_target_x86(ins)
            if slot is not None and elf.deref(slot) == 0x90C7F0:
                if detach_pos is None:
                    detach_pos = idx
            elif ins.op_str == "0x404df0":
                if rx_pos is None:
                    rx_pos = idx
    require(detach_pos is not None and rx_pos is not None, "Linux 0x480820 missing detach/rx drop")
    require(detach_pos < rx_pos, f"Linux drop order inverted: detach={detach_pos} rx={rx_pos}")

    # Confirm 0x90c7f0 (Thread::drop) calls pthread_detach (never pthread_join)
    th_drop = list(elf.dis(0x90C7F0, frames[0x90C7F0] - 0x90C7F0))
    rel = subprocess.check_output(["readelf", "-Wr", str(path)], text=True, env=ENV)
    slot_names = {
        int(a, 16): sym.split("@")[0]
        for a, sym in re.findall(
            r"^([0-9a-f]+)\s+\w+\s+R_X86_64_(?:GLOB_DAT|JUMP_SLOT)\s+\w+\s+(\S+)", rel, re.M
        )
    }
    th_targets = []
    for ins in th_drop:
        if ins.mnemonic in ("call", "jmp"):
            slot = _rip_target_x86(ins)
            if slot in slot_names:
                th_targets.append(slot_names[slot])
    require("pthread_detach" in th_targets and "pthread_join" not in th_targets,
            f"Linux Thread::drop targets unexpected: {th_targets}")

    # 2) ffi_deinitialize_layer at 0x436240: only from_sys (0x8dbc30), optional dealloc, gdext_on_level_deinit (0x8b9870)
    deinit_va = 0x436240
    deinit_insns = list(elf.dis(deinit_va, 0x436285 - deinit_va))
    deinit_callees = []
    for ins in deinit_insns:
        if ins.mnemonic in ("call", "jmp"):
            slot = _rip_target_x86(ins)
            if slot is not None:
                deinit_callees.append(hex(elf.deref(slot)))
    require(
        deinit_callees == ["0x8dbc30", "0x528070", "0x8b9870"],
        f"Linux ffi_deinitialize_layer callees changed: {deinit_callees}",
    )

    # 3) GraphwarBackend::stop_client at 0x5147f0: disconnect (0x516370) then drop_client (0x5215a0)
    stop_va = 0x5147F0
    stop_insns = list(elf.dis(stop_va, 0x514840 - stop_va))
    disc_pos = drop_cli_pos = None
    for idx, ins in enumerate(stop_insns):
        if ins.mnemonic == "call":
            slot = _rip_target_x86(ins)
            if slot is not None and elf.deref(slot) == 0x516370:
                disc_pos = idx
            elif ins.op_str == "0x5215a0":
                drop_cli_pos = idx
    require(disc_pos is not None and drop_cli_pos is not None and disc_pos < drop_cli_pos,
            "Linux stop_client ordering mismatch")

    return {
        "platform": "linux_x86_64",
        "thread_drop_entry": hex(drop_va),
        "handle_op": "pthread_detach",
        "handle_before_receiver": detach_pos < rx_pos,
        "deinit_entry": hex(deinit_va),
        "deinit_has_worker_wait": False,
        "deinit_callees": deinit_callees,
        "stop_client_entry": hex(stop_va),
    }


def _verify_win_drop_and_deinit(drop_calls: list[str], deinit_calls: list[str], stop_calls: list[str]) -> None:
    require("CloseHandle" in drop_calls, f"Windows ThreadData drop missing CloseHandle: {drop_calls}")
    require("WaitForSingleObject" not in drop_calls, f"Windows ThreadData drop unexpectedly joins: {drop_calls}")
    rx_idx = next((i for i, c in enumerate(drop_calls) if "mpmc::Receiver" in c and "::drop" in c), None)
    ch_idx = drop_calls.index("CloseHandle")
    require(rx_idx is not None and ch_idx < rx_idx, f"Windows drop order mismatch: {drop_calls}")
    require(
        any("InitLevel::from_sys" in c for c in deinit_calls)
        and any("gdext_on_level_deinit" in c for c in deinit_calls)
        and not any("bot_workers" in c or "shutdown" in c or "WaitForSingleObject" in c for c in deinit_calls),
        f"Windows ffi_deinitialize_layer unexpected callees: {deinit_calls}",
    )
    disc_idx = next((i for i, c in enumerate(stop_calls) if "GraphwarGameClient::disconnect" in c), None)
    drop_idx = next((i for i, c in enumerate(stop_calls) if "drop_in_place<" in c and "GraphwarGameClient>" in c), None)
    require(disc_idx is not None and drop_idx is not None and disc_idx < drop_idx,
            f"Windows stop_client ordering mismatch: {stop_calls}")


def audit_windows_original(path: Path) -> dict:
    pe = win_names.PE(path)
    base = pe.image_base
    pdata = dict(pe.pdata_funcs())
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    nm = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True, env=ENV)
    syms = {}
    by_name = {}
    for line in nm.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            rva = int(parts[0], 16) - base
            syms[rva] = parts[2]
            by_name.setdefault(parts[2], []).append(rva)

    # Confirm no on_stage_deinit symbol exists in original Windows 2.0.60
    require(not any("on_stage_deinit" in n for n in by_name), "Unexpected on_stage_deinit in Windows original")

    def calls_before_ret(rva: int) -> list[str]:
        end = pdata[rva]
        out = []
        for ins in md.disasm(pe.read(base + rva, end - rva), base + rva):
            if ins.mnemonic in ("call", "jmp") and ins.op_str.startswith("0x"):
                t = int(ins.op_str, 16) - base
                if t in syms:
                    out.append(syms[t])
                if ins.mnemonic == "jmp" and t in syms and "Receiver" in syms[t]:
                    break
            elif ins.mnemonic == "ret" and out:
                break
        return out

    td_rva = by_name["core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_computer_player_manager::ThreadData>>"][0]
    deinit_rva = by_name["godot_core::init::ffi_deinitialize_layer"][0]
    stop_rva = by_name["graphwarrust::graphwar_backend::GraphwarBackend::stop_client"][0]

    drop_calls = calls_before_ret(td_rva)
    deinit_calls = calls_before_ret(deinit_rva)
    stop_calls = calls_before_ret(stop_rva)
    _verify_win_drop_and_deinit(drop_calls, deinit_calls, stop_calls)

    return {
        "platform": "windows_x86_64",
        "thread_drop_entry": hex(td_rva),
        "handle_op": "CloseHandle",
        "handle_before_receiver": True,
        "deinit_entry": hex(deinit_rva),
        "deinit_has_worker_wait": False,
        "deinit_callees": deinit_calls,
        "stop_client_entry": hex(stop_rva),
    }


def audit_android_original(path: Path) -> dict:
    elf = Elf(path)
    nm = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True, env=ENV)
    syms = {}
    by_name = {}
    for line in nm.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            addr = int(parts[0], 16)
            syms[addr] = parts[2]
            by_name.setdefault(parts[2], []).append(addr)

    require(not any("on_stage_deinit" in n for n in by_name), "Unexpected on_stage_deinit in Android original")
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    def a64_calls(start: int, size: int) -> list[str]:
        out = []
        for ins in md.disasm(elf.read(start, size), start):
            if ins.mnemonic in ("bl", "b") and ins.op_str.startswith("#0x"):
                t = int(ins.op_str[1:], 16)
                if t in syms:
                    out.append(syms[t])
                    if ins.mnemonic == "b" and "Receiver" in syms[t]:
                        break
            elif ins.mnemonic == "ret" and out:
                break
        return out

    td_va = by_name["core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_computer_player_manager::ThreadData>>"][0]
    deinit_va = by_name["godot_core::init::ffi_deinitialize_layer"][0]
    drop_calls = a64_calls(td_va, 0x60)
    deinit_calls = a64_calls(deinit_va, 0x60)

    jh_idx = next((i for i, c in enumerate(drop_calls) if "JoinHandle" in c), None)
    rx_idx = next((i for i, c in enumerate(drop_calls) if "mpmc::Receiver" in c and "::drop" in c), None)
    require(jh_idx is not None and rx_idx is not None and jh_idx < rx_idx,
            f"Android ThreadData drop order mismatch: {drop_calls}")
    require(
        any("InitLevel::from_sys" in c for c in deinit_calls)
        and any("gdext_on_level_deinit" in c for c in deinit_calls)
        and not any("bot_workers" in c or "shutdown" in c for c in deinit_calls),
        f"Android ffi_deinitialize_layer unexpected callees: {deinit_calls}",
    )

    return {
        "platform": "android_arm64",
        "thread_drop_entry": hex(td_va),
        "handle_op": "drop_in_place<Option<JoinHandle<()>>> (pthread_detach)",
        "handle_before_receiver": True,
        "deinit_entry": hex(deinit_va),
        "deinit_has_worker_wait": False,
        "deinit_callees": deinit_calls,
    }


def audit_macos_original(path: Path, arch: str) -> dict:
    nm = subprocess.check_output(["llvm-nm", "-C", "--defined-only", str(path)], text=True, env=ENV)
    by_name = {}
    for line in nm.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            by_name.setdefault(parts[2], []).append(int(parts[0], 16))
    require(not any("on_stage_deinit" in n for n in by_name), f"Unexpected on_stage_deinit in macOS {arch}")

    td_va = next(v[0] for k, v in by_name.items() if "Option<graphwarrust::graphwar_computer_player_manager::ThreadData>" in k and "drop_glue" in k)
    deinit_va = next(v[0] for k, v in by_name.items() if "ffi_deinitialize_layer" in k and "GraphwarExtension" in k and "closure" not in k)

    def dis_calls(va: int, span: int) -> list[str]:
        out = subprocess.check_output(
            ["llvm-objdump", "-d", "-C", f"--start-address={va:#x}", f"--stop-address={va + span:#x}", str(path)],
            text=True,
            env=ENV,
        )
        calls = []
        for line in out.splitlines():
            if re.search(r"\b(callq|jmp|bl|b)\b", line) and "<" in line:
                m = re.search(r"<(.+)>$", line.strip())
                if m and "+0x" not in m.group(1):
                    calls.append(m.group(1))
        return calls

    drop_calls = dis_calls(td_va, 0x90)
    deinit_calls = dis_calls(deinit_va, 0x60)

    th_idx = next((i for i, c in enumerate(drop_calls) if "sys::thread::unix::Thread" in c and "Drop>::drop" in c), None)
    rx_idx = next((i for i, c in enumerate(drop_calls) if "mpmc::Receiver" in c and "Drop>::drop" in c), None)
    require(th_idx is not None and rx_idx is not None and th_idx < rx_idx,
            f"macOS {arch} ThreadData drop order mismatch: {drop_calls}")
    require(
        any(("InitLevel>::from_sys" in c or "InitLevel::from_sys" in c) for c in deinit_calls)
        and any("gdext_on_level_deinit" in c for c in deinit_calls)
        and not any("bot_workers" in c or "shutdown" in c for c in deinit_calls),
        f"macOS {arch} ffi_deinitialize_layer unexpected callees: {deinit_calls}",
    )

    return {
        "platform": f"macos_{arch}",
        "thread_drop_entry": hex(td_va),
        "handle_op": "sys::thread::unix::Thread::drop (pthread_detach)",
        "handle_before_receiver": True,
        "deinit_entry": hex(deinit_va),
        "deinit_has_worker_wait": False,
        "deinit_callees": deinit_calls,
    }


def audit_rebuilt_source() -> dict:
    lib_rs = (REPO_ROOT / "src/lib.rs").read_text(encoding="utf-8")
    cpm_rs = (REPO_ROOT / "src/graphwar_computer_player_manager.rs").read_text(encoding="utf-8")
    evo_rs = (REPO_ROOT / "src/graphwar_function_evolutionator.rs").read_text(encoding="utf-8")
    bw_rs = (REPO_ROOT / "compat/runtime/bot_workers.rs").read_text(encoding="utf-8")
    srv_rs = (REPO_ROOT / "src/graphwar_game_server.rs").read_text(encoding="utf-8")
    bk_rs = (REPO_ROOT / "src/graphwar_backend.rs").read_text(encoding="utf-8")
    cr_rs = (REPO_ROOT / "src/graphwar_crash_reporter.rs").read_text(encoding="utf-8")

    require("bot_workers::WORKERS.start();" in lib_rs, "src/lib.rs missing WORKERS.start()")
    require("bot_workers::WORKERS.shutdown();" in lib_rs, "src/lib.rs missing WORKERS.shutdown()")
    require("linux_signals::restore();" in lib_rs, "src/lib.rs missing linux_signals::restore()")
    require("impl Drop for ThreadData" in cpm_rs and "WORKERS.retire(handle)" in cpm_rs,
            "graphwar_computer_player_manager.rs missing ThreadData::drop retire")
    require("WORKERS.is_closing()" in evo_rs, "graphwar_function_evolutionator.rs missing is_closing()")
    require("WORKERS.retire(handle)" in cr_rs, "graphwar_crash_reporter.rs missing WORKERS.retire()")
    require("thread.join()" in srv_rs, "graphwar_game_server.rs missing server thread.join()")
    require("client.disconnect()" in bk_rs and "server.stop()" in bk_rs,
            "graphwar_backend.rs missing Drop disconnect+stop")

    # Document exact non-gdext ThreadData field declaration order vs gdext Drop order
    m = re.search(r"pub struct ThreadData\s*\{([^}]+)\}", cpm_rs, re.S)
    require(m is not None, "ThreadData struct not found")
    body = m.group(1)
    rx_decl = body.find("receiver:")
    hd_decl = body.find("handle:")
    require(0 <= rx_decl < hd_decl, "Unexpected ThreadData field declaration order")

    return {
        "gdext_drop_order": "Drop::drop retires handle -> Receiver drops (handle before receiver, matches original)",
        "non_gdext_drop_order": "receiver declared before handle under #[repr(C)] without impl Drop (receiver before handle)",
        "deinit_sequence": ["linux_signals::restore", "bot_workers::WORKERS.shutdown", "graphwar_logger::clear_global_logger"],
        "retire_callsites": ["src/graphwar_computer_player_manager.rs", "src/graphwar_crash_reporter.rs"],
        "early_stop_site": "src/graphwar_function_evolutionator.rs::search_timer",
        "bot_workers_sha256": sha256(bw_rs.encode("utf-8")).hexdigest(),
    }


def check_originals(ref_dir: Path) -> dict:
    results = {}
    for key, (rel, expected_sha) in ORIGINAL_PINS.items():
        path = ref_dir / rel
        require(path.is_file(), f"missing original binary: {path}")
        actual = file_sha256(path)
        require(actual == expected_sha, f"{key} sha256 mismatch: {actual} != {expected_sha}")
        if key == "linux":
            results[key] = audit_linux_original(path)
        elif key == "windows":
            results[key] = audit_windows_original(path)
        elif key == "android":
            results[key] = audit_android_original(path)
        elif key == "macos_x86_64":
            results[key] = audit_macos_original(path, "x86_64")
        elif key == "macos_arm64":
            results[key] = audit_macos_original(path, "arm64")
    results["rebuilt_source"] = audit_rebuilt_source()
    return results


# ---------------------------------------------------------------------------
# 2. Controlled live OS-thread dlopen/dlclose paired experiments (real bot_workers.rs)
# ---------------------------------------------------------------------------

WORKER_CDYLIB_RS = r"""
#![allow(dead_code)]

#[path = "__BOT_WORKERS_RS__"]
mod bot_workers;

use std::ffi::c_void;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::mpsc::{self, Receiver};
use std::thread::{self, JoinHandle};
use std::time::Duration;

// Mirror godot_ffi::linux_reload_workaround: when SUPPRESS_TLS_ATEXIT is true
// (matching Godot debug/hot-reload builds, §19.1 / bot_tls_detach.py),
// __cxa_thread_atexit_impl does not register TLS destructors with glibc so
// dlclose actually unmaps .text. When false (matching Linux 2.0.60 release,
// §510), it forwards to RTLD_NEXT so glibc pins the DSO across dlclose.
static SUPPRESS_TLS_ATEXIT: AtomicBool = AtomicBool::new(true);

unsafe extern "C" {
    fn dlsym(handle: *mut c_void, symbol: *const i8) -> *mut c_void;
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn __cxa_thread_atexit_impl(
    dtor: *mut c_void,
    obj: *mut c_void,
    dso_handle: *mut c_void,
) -> i32 {
    if SUPPRESS_TLS_ATEXIT.load(Ordering::SeqCst) {
        return 0;
    }
    let rtld_next = (-1isize) as *mut c_void;
    let next = unsafe { dlsym(rtld_next, c"__cxa_thread_atexit_impl".as_ptr()) };
    if next.is_null() {
        return 0;
    }
    let f: unsafe extern "C" fn(*mut c_void, *mut c_void, *mut c_void) -> i32 =
        unsafe { std::mem::transmute(next) };
    unsafe { f(dtor, obj, dso_handle) }
}

// Mode IDs:
// 0 = protected_early_stop   (WORKERS.retire + is_closing() early stop + WORKERS.shutdown())
// 1 = protected_no_early_stop (WORKERS.retire + WORKERS.shutdown(), ignoring is_closing())
// 2 = unprotected_without_wait (detach on drop, no WORKERS.shutdown() -> unmap SIGSEGV)
// 3 = unprotected_tls_pinned  (detach on drop + TLS dtor via __cxa_thread_atexit_impl -> PRESENT + dangling)

#[repr(C)]
pub struct SharedState {
    pub started: AtomicU32,
    pub release_after_dlclose: AtomicU32,
    pub alive: AtomicU32,
    pub gens: AtomicU32,
    pub rx_closed_seen: AtomicU32,
    pub drop_seq_len: AtomicU32,
    // 1 = handle_retired, 2 = handle_detached, 3 = receiver_dropped
    pub drop_seq: [AtomicU32; 4],
    pub max_gens: u32,
    pub gen_sleep_us: u32,
}

impl SharedState {
    fn push_event(&self, code: u32) {
        let idx = self.drop_seq_len.fetch_add(1, Ordering::SeqCst) as usize;
        if idx < self.drop_seq.len() {
            self.drop_seq[idx].store(code, Ordering::SeqCst);
        }
    }
}

struct TrackedReceiver {
    _rx: Receiver<u32>,
    state: *const SharedState,
}

impl Drop for TrackedReceiver {
    fn drop(&mut self) {
        // SAFETY: state outlives the drop call on the main thread.
        unsafe { (*self.state).push_event(3) };
    }
}

struct ProtectedThreadData {
    _receiver: TrackedReceiver,
    handle: Option<JoinHandle<()>>,
    state: *const SharedState,
}

impl Drop for ProtectedThreadData {
    fn drop(&mut self) {
        if let Some(h) = self.handle.take() {
            // SAFETY: state outlives the drop call on the main thread.
            unsafe { (*self.state).push_event(1) };
            bot_workers::WORKERS.retire(h);
        }
    }
}

struct UnprotectedThreadData {
    handle: Option<JoinHandle<()>>,
    _receiver: TrackedReceiver,
    state: *const SharedState,
}

impl Drop for UnprotectedThreadData {
    fn drop(&mut self) {
        // Match original Linux/Windows/Android/macOS drop order: detach handle BEFORE closing receiver.
        if let Some(h) = self.handle.take() {
            unsafe { (*self.state).push_event(2) };
            drop(h);
        }
    }
}

struct TlsGuard(u64);
impl Drop for TlsGuard {
    fn drop(&mut self) {
        std::hint::black_box(self.0);
    }
}

thread_local! {
    static TLS_PIN: std::cell::RefCell<Option<TlsGuard>> = const { std::cell::RefCell::new(None) };
}

#[unsafe(no_mangle)]
pub extern "C" fn r02_start_and_drop(mode: u32, state_ptr: *const SharedState) {
    SUPPRESS_TLS_ATEXIT.store(mode != 3, Ordering::SeqCst);
    if mode == 0 || mode == 1 {
        bot_workers::WORKERS.start();
    }
    let state_addr = state_ptr as usize;
    let (tx, rx) = mpsc::channel::<u32>();
    let handle = thread::spawn(move || {
        let state = unsafe { &*(state_addr as *const SharedState) };
        state.alive.store(1, Ordering::SeqCst);
        if mode == 3 {
            // Register a thread-local destructor (__cxa_thread_atexit_impl), mirroring release rand::thread_rng().
            TLS_PIN.with(|cell| {
                *cell.borrow_mut() = Some(TlsGuard(0xdead_beef));
            });
        }
        state.started.store(1, Ordering::SeqCst);
        for g in 0..state.max_gens {
            if mode == 0 && bot_workers::WORKERS.is_closing() {
                break;
            }
            if mode == 2 || mode == 3 {
                // Spin-wait until main finishes dlclose, then keep executing inside this .so's .text.
                while state.release_after_dlclose.load(Ordering::SeqCst) == 0 {
                    thread::sleep(Duration::from_micros(500));
                }
            }
            thread::sleep(Duration::from_micros(state.gen_sleep_us as u64));
            state.gens.store(g + 1, Ordering::SeqCst);
        }
        if tx.send(state.gens.load(Ordering::SeqCst)).is_err() {
            state.rx_closed_seen.store(1, Ordering::SeqCst);
        }
        state.alive.store(0, Ordering::SeqCst);
    });

    // Wait until the OS worker thread is genuinely live inside this .so before dropping ThreadData.
    let state = unsafe { &*state_ptr };
    while state.started.load(Ordering::SeqCst) == 0 {
        thread::sleep(Duration::from_micros(200));
    }

    if mode == 0 || mode == 1 {
        let td = ProtectedThreadData {
            _receiver: TrackedReceiver { _rx: rx, state: state_ptr },
            handle: Some(handle),
            state: state_ptr,
        };
        drop(td);
    } else {
        let td = UnprotectedThreadData {
            handle: Some(handle),
            _receiver: TrackedReceiver { _rx: rx, state: state_ptr },
            state: state_ptr,
        };
        drop(td);
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn r02_deinit(mode: u32) {
    if mode == 0 || mode == 1 {
        bot_workers::WORKERS.shutdown();
    }
}
"""

HOST_RUNNER_C = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <inttypes.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>

typedef struct {
    volatile uint32_t started;
    volatile uint32_t release_after_dlclose;
    volatile uint32_t alive;
    volatile uint32_t gens;
    volatile uint32_t rx_closed_seen;
    volatile uint32_t drop_seq_len;
    volatile uint32_t drop_seq[4];
    uint32_t max_gens;
    uint32_t gen_sleep_us;
} SharedState;

static uintptr_t g_text_lo = 0;
static uintptr_t g_text_hi = 0;
static unsigned char g_altstack[65536];

static int find_so_exec_range(const char *so_path, uintptr_t *lo_out, uintptr_t *hi_out) {
    FILE *f = fopen("/proc/self/maps", "r");
    if (!f) return -1;
    char line[1024];
    uintptr_t lo = 0, hi = 0;
    int found = 0;
    while (fgets(line, sizeof(line), f)) {
        uintptr_t a = 0, b = 0;
        char perms[8] = {0};
        char path[512] = {0};
        if (sscanf(line, "%" SCNxPTR "-%" SCNxPTR " %7s %*s %*s %*s %511[^\n]", &a, &b, perms, path) >= 3) {
            if (strstr(path, so_path) && strchr(perms, 'x')) {
                if (!found || a < lo) lo = a;
                if (!found || b > hi) hi = b;
                found = 1;
            }
        }
    }
    fclose(f);
    if (lo_out) *lo_out = lo;
    if (hi_out) *hi_out = hi;
    return found;
}

static void write_str(const char *s) {
    ssize_t unused = write(2, s, strlen(s));
    (void)unused;
}

static void write_hex(uintptr_t v) {
    char buf[20];
    buf[0] = '0';
    buf[1] = 'x';
    const char *hex = "0123456789abcdef";
    for (int i = 0; i < 16; i++) {
        buf[2 + i] = hex[(v >> ((15 - i) * 4)) & 0xf];
    }
    buf[18] = '\0';
    write_str(buf);
}

static void segv_handler(int sig, siginfo_t *info, void *uctx) {
    ucontext_t *uc = (ucontext_t *)uctx;
    uintptr_t rip = (uintptr_t)uc->uc_mcontext.gregs[REG_RIP];
    uintptr_t addr = (uintptr_t)(info ? info->si_addr : NULL);
    int in_range = (g_text_lo != 0 && rip >= g_text_lo && rip < g_text_hi) ? 1 : 0;
    write_str("FAULT_SIGSEGV rip=");
    write_hex(rip);
    write_str(" si_addr=");
    write_hex(addr);
    write_str(" text_lo=");
    write_hex(g_text_lo);
    write_str(" text_hi=");
    write_hex(g_text_hi);
    write_str(in_range ? " in_unmapped_text=1\n" : " in_unmapped_text=0\n");
    signal(sig, SIG_DFL);
    raise(sig);
}

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

int main(int argc, char **argv) {
    if (argc != 5) {
        fprintf(stderr, "usage: %s <so_path> <mode> <max_gens> <gen_sleep_us>\n", argv[0]);
        return 2;
    }
    const char *so_path = argv[1];
    uint32_t mode = (uint32_t)strtoul(argv[2], NULL, 10);
    uint32_t max_gens = (uint32_t)strtoul(argv[3], NULL, 10);
    uint32_t gen_sleep_us = (uint32_t)strtoul(argv[4], NULL, 10);

    stack_t ss;
    ss.ss_sp = g_altstack;
    ss.ss_size = sizeof(g_altstack);
    ss.ss_flags = 0;
    sigaltstack(&ss, NULL);

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_sigaction = segv_handler;
    sa.sa_flags = SA_SIGINFO | SA_ONSTACK;
    sigaction(SIGSEGV, &sa, NULL);

    // Match Godot 4.7.2 Linux host (0x14a71ee: mov esi, 0x0a -> RTLD_NOW | RTLD_DEEPBIND)
    // so the extension's exported __cxa_thread_atexit_impl interposes before libc.so.6.
    void *h = dlopen(so_path, RTLD_NOW | RTLD_DEEPBIND);
    if (!h) {
        fprintf(stderr, "dlopen failed: %s\n", dlerror());
        return 3;
    }
    int before_mapped = find_so_exec_range(so_path, &g_text_lo, &g_text_hi);
    void (*start_fn)(uint32_t, const SharedState *) = dlsym(h, "r02_start_and_drop");
    void (*deinit_fn)(uint32_t) = dlsym(h, "r02_deinit");
    if (!start_fn || !deinit_fn) {
        fprintf(stderr, "dlsym failed\n");
        return 4;
    }

    static SharedState st;
    memset(&st, 0, sizeof(st));
    st.max_gens = max_gens;
    st.gen_sleep_us = gen_sleep_us;

    start_fn(mode, &st);
    uint64_t t0 = now_ns();
    deinit_fn(mode);
    uint64_t t1 = now_ns();
    uint32_t alive_after_deinit = st.alive;
    uint32_t gens_at_deinit = st.gens;

    int close_rc = dlclose(h);
    int after_mapped = find_so_exec_range(so_path, NULL, NULL);

    printf(
        "PRE_RELEASE mode=%u before_mapped=%d after_mapped=%d dlclose_rc=%d "
        "deinit_us=%" PRIu64 " alive_after_deinit=%u gens_at_deinit=%u "
        "drop_seq=%u,%u text_lo=0x%" PRIxPTR " text_hi=0x%" PRIxPTR "\n",
        mode, before_mapped, after_mapped, close_rc,
        (t1 - t0) / 1000ULL, alive_after_deinit, gens_at_deinit,
        st.drop_seq[0], st.drop_seq[1], g_text_lo, g_text_hi
    );
    fflush(stdout);

    st.release_after_dlclose = 1;
    if (mode == 2 || mode == 3) {
        // Give the detached worker time to execute inside the (unmapped or TLS-pinned) .so.
        for (int i = 0; i < 40; i++) {
            usleep(10000);
            if (mode == 3 && st.gens >= 3) break;
        }
    }
    uint32_t gens_after_wait = st.gens;
    uint32_t alive_after_wait = st.alive;
    // For mode 3, wait for worker to finish cleanly before exit so exit status is clean.
    if (mode == 3) {
        for (int i = 0; i < 200 && st.alive; i++) usleep(5000);
    }
    printf(
        "POST_WAIT mode=%u gens_after_wait=%u alive_after_wait=%u rx_closed_seen=%u\n",
        mode, gens_after_wait, alive_after_wait, st.rx_closed_seen
    );
    fflush(stdout);
    return 0;
}
"""


def _parse_kv_line(text: str, prefix: str) -> dict[str, str] | None:
    for line in text.splitlines():
        if line.startswith(prefix + " "):
            out = {}
            for tok in line[len(prefix) + 1 :].split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    out[k] = v
            return out
    return None


def run_live_dlclose_experiments(rustc_bin: str = "rustc", cc_bin: str = "cc") -> dict:
    bot_workers_rs = (REPO_ROOT / "compat/runtime/bot_workers.rs").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="r02-bot-unload-") as td:
        tmp = Path(td)
        rs_path = tmp / "worker.rs"
        so_path = tmp / "libworker.so"
        c_path = tmp / "runner.c"
        bin_path = tmp / "runner"

        rs_path.write_text(
            WORKER_CDYLIB_RS.replace("__BOT_WORKERS_RS__", str(bot_workers_rs)),
            encoding="utf-8",
        )
        c_path.write_text(HOST_RUNNER_C, encoding="utf-8")

        subprocess.run(
            [
                rustc_bin,
                "--edition=2024",
                "--crate-type=cdylib",
                "-C",
                "opt-level=2",
                str(rs_path),
                "-o",
                str(so_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [cc_bin, "-O2", str(c_path), "-ldl", "-pthread", "-o", str(bin_path)],
            check=True,
            capture_output=True,
            text=True,
        )

        # 25 generations * 10 ms = 250 ms full budget; early stop interrupts after 1 gen (~10 ms).
        max_gens = 25
        gen_sleep_us = 10_000
        modes = (
            (0, "protected_early_stop"),
            (1, "protected_no_early_stop"),
            (2, "unprotected_without_wait"),
            (3, "unprotected_tls_pinned"),
        )
        results = {}
        for mode_id, name in modes:
            proc = subprocess.run(
                [str(bin_path), str(so_path), str(mode_id), str(max_gens), str(gen_sleep_us)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            pre = _parse_kv_line(proc.stdout, "PRE_RELEASE")
            post = _parse_kv_line(proc.stdout, "POST_WAIT")
            fault = _parse_kv_line(proc.stderr, "FAULT_SIGSEGV")
            require(pre is not None, f"{name}: missing PRE_RELEASE output (rc={proc.returncode}, err={proc.stderr!r})")
            rec = {
                "returncode": proc.returncode,
                "before_mapped": int(pre["before_mapped"]),
                "after_mapped": int(pre["after_mapped"]),
                "dlclose_rc": int(pre["dlclose_rc"]),
                "deinit_ms": round(int(pre["deinit_us"]) / 1000.0, 3),
                "alive_after_deinit": int(pre["alive_after_deinit"]),
                "gens_at_deinit": int(pre["gens_at_deinit"]),
                "drop_seq": pre["drop_seq"],
                "gens_after_wait": int(post["gens_after_wait"]) if post else None,
                "rx_closed_seen": int(post["rx_closed_seen"]) if post else None,
                "fault": fault,
            }
            results[name] = rec

        # Strict assertions on all 4 paired modes (using require(), never bare assert)
        m0 = results["protected_early_stop"]
        require(m0["returncode"] == 0, f"protected_early_stop failed: {m0}")
        require(m0["before_mapped"] == 1 and m0["after_mapped"] == 0 and m0["dlclose_rc"] == 0,
                f"protected_early_stop did not cleanly unmap: {m0}")
        require(m0["alive_after_deinit"] == 0 and m0["rx_closed_seen"] == 1,
                f"protected_early_stop worker still alive or missed rx close: {m0}")
        require(m0["drop_seq"] == "1,3", f"protected_early_stop expected retire(1) before rx_drop(3): {m0}")
        require(m0["gens_at_deinit"] < max_gens, f"protected_early_stop did not stop early: {m0}")

        m1 = results["protected_no_early_stop"]
        require(m1["returncode"] == 0 and m1["after_mapped"] == 0 and m1["alive_after_deinit"] == 0,
                f"protected_no_early_stop failed: {m1}")
        require(m1["gens_at_deinit"] == max_gens, f"protected_no_early_stop did not run full budget: {m1}")
        require(m1["deinit_ms"] > m0["deinit_ms"] * 3.0,
                f"early_stop did not measurably reduce exit latency: early={m0['deinit_ms']}ms full={m1['deinit_ms']}ms")

        m2 = results["unprotected_without_wait"]
        require(m2["before_mapped"] == 1 and m2["after_mapped"] == 0 and m2["dlclose_rc"] == 0,
                f"unprotected_without_wait did not unmap .text: {m2}")
        require(m2["alive_after_deinit"] == 1 and m2["drop_seq"] == "2,3",
                f"unprotected_without_wait expected detach(2) before rx_drop(3) and live worker: {m2}")
        require(m2["returncode"] == -signal.SIGSEGV,
                f"unprotected_without_wait expected SIGSEGV (-11), got {m2['returncode']}: {m2}")
        require(m2["fault"] is not None and m2["fault"].get("in_unmapped_text") == "1",
                f"unprotected_without_wait fault PC not proven inside unmapped .text: {m2}")

        m3 = results["unprotected_tls_pinned"]
        require(m3["returncode"] == 0 and m3["before_mapped"] == 1 and m3["after_mapped"] == 1 and m3["dlclose_rc"] == 0,
                f"unprotected_tls_pinned expected glibc TLS pin (after_mapped=1): {m3}")
        require(m3["alive_after_deinit"] == 1 and m3["drop_seq"] == "2,3",
                f"unprotected_tls_pinned expected dangling live worker: {m3}")
        require(m3["gens_after_wait"] is not None and m3["gens_after_wait"] > m3["gens_at_deinit"],
                f"unprotected_tls_pinned worker did not keep executing after dlclose: {m3}")

        return results


# ---------------------------------------------------------------------------
# 3. Negative tamper controls
# ---------------------------------------------------------------------------

def expect_rejected(label: str, fn, *args) -> None:
    try:
        fn(*args)
    except ValueError as exc:
        print(f"  [neg-ok] {label}: rejected ({exc})")
        return
    raise ValueError(f"negative control {label!r} unexpectedly passed")


def run_negative_controls() -> None:
    # 1) Inverted Windows ThreadData drop order (Receiver before CloseHandle)
    expect_rejected(
        "win_drop_inverted",
        _verify_win_drop_and_deinit,
        ["<std::sync::mpmc::Receiver<T> as core::ops::drop::Drop>::drop", "CloseHandle"],
        ["InitLevel::from_sys", "gdext_on_level_deinit"],
        ["GraphwarGameClient::disconnect", "drop_in_place<GraphwarGameClient>"],
    )
    # 2) Original Windows ThreadData calling WaitForSingleObject (join instead of detach)
    expect_rejected(
        "win_drop_join",
        _verify_win_drop_and_deinit,
        ["CloseHandle", "WaitForSingleObject", "<std::sync::mpmc::Receiver<T> as Drop>::drop"],
        ["InitLevel::from_sys", "gdext_on_level_deinit"],
        ["GraphwarGameClient::disconnect", "drop_in_place<GraphwarGameClient>"],
    )
    # 3) Original Windows ffi_deinitialize_layer calling bot_workers::shutdown
    expect_rejected(
        "win_deinit_unexpected_wait",
        _verify_win_drop_and_deinit,
        ["CloseHandle", "<std::sync::mpmc::Receiver<T> as Drop>::drop"],
        ["InitLevel::from_sys", "bot_workers::Registry::shutdown", "gdext_on_level_deinit"],
        ["GraphwarGameClient::disconnect", "drop_in_place<GraphwarGameClient>"],
    )
    # 4) Inverted stop_client order (drop before disconnect)
    expect_rejected(
        "win_stop_client_inverted",
        _verify_win_drop_and_deinit,
        ["CloseHandle", "<std::sync::mpmc::Receiver<T> as Drop>::drop"],
        ["InitLevel::from_sys", "gdext_on_level_deinit"],
        ["drop_in_place<GraphwarGameClient>", "GraphwarGameClient::disconnect"],
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref-dir", type=Path, help="Read-only .reference directory (auto-resolved if omitted)")
    ap.add_argument("--check-originals", action="store_true", help="Audit all 5 original 2.0.60 binaries and rebuilt src/")
    ap.add_argument("--live-dlclose", action="store_true", help="Run 4-mode live OS-thread dlopen/dlclose paired experiments")
    ap.add_argument("--negative", action="store_true", help="Run tamper rejection negative controls")
    ap.add_argument("--json", type=Path, help="Optional path to write JSON report")
    args = ap.parse_args()
    if not (args.check_originals or args.live_dlclose or args.negative):
        ap.error("select at least one of --check-originals, --live-dlclose, --negative")

    report = {}
    if args.check_originals:
        ref_dir = resolve_ref_dir(args.ref_dir)
        report["originals"] = check_originals(ref_dir)
        print("PASS --check-originals (5 original 2.0.60 binaries + rebuilt src/ hooks verified)")
        for k, v in report["originals"].items():
            if k == "rebuilt_source":
                print(f"  rebuilt: deinit={v['deinit_sequence']} gdext={v['gdext_drop_order']}")
            else:
                print(f"  {k:13s}: drop={v['thread_drop_entry']} ({v['handle_op']} before rx={v['handle_before_receiver']}), "
                      f"deinit={v['deinit_entry']} wait={v['deinit_has_worker_wait']}")
    if args.live_dlclose:
        report["live_dlclose"] = run_live_dlclose_experiments()
        print("PASS --live-dlclose (4 paired OS-thread dlopen/dlclose modes verified)")
        for k, v in report["live_dlclose"].items():
            fault_info = f" fault_in_unmapped_text={v['fault']['in_unmapped_text']} rip={v['fault']['rip']}" if v["fault"] else ""
            print(f"  {k:24s}: rc={v['returncode']:3d} deinit={v['deinit_ms']:6.2f}ms "
                  f"maps={v['before_mapped']}->{v['after_mapped']} alive_at_deinit={v['alive_after_deinit']} "
                  f"gens={v['gens_at_deinit']}->{v['gens_after_wait']} drop_seq={v['drop_seq']}{fault_info}")
    if args.negative:
        run_negative_controls()
        report["negative"] = "PASS"
        print("PASS --negative (4 tamper controls rejected)")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
