#!/usr/bin/env python3
"""R02 Pillar 1: Windows chat length read (§621) 41-slice historical & IR/codegen audit.

Audits all 41 pinned original release slices (11 Linux, 10 Windows, 19 macOS x86_64/arm64,
1 Android arm64) for GraphwarRemoteEventHandler::handle_client_remote_event ChatMessageRequest
(tag 70) field-read timing relative to RefCell::borrow_mut(), GraphwarEventQueue::add_event
inlining, rustc commit hash, and src/graphwar_remote_event_handler.rs panic::Location count.

Modes:
  --check-history     Audit all 41 original slices from .reference/.
  --check-player-dll  Inspect a rebuilt Windows x86_64 GNU player DLL's ChatMessageRequest arm.
  --check-player-so   Inspect a rebuilt Linux x86_64 player ELF's ChatMessageRequest arm.
  --negative          Run tamper/classification negative controls.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from desktop_history import RUST, release_path, releases
from replay_clock_disasm import Elf
import win_names

ANDROID_SHA256 = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
RUSTC_EARLY = "129f3b9964af4d4a709d1383930ade12dfe7c081"
RUSTC_196 = "ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96"

# Expected classification across all 41 original release slices:
# Only Windows 2.0.56, 2.0.57, 2.0.60 (3/41) inline add_event on Win64 and sink
# event.message.len (+0x18) after RefCell::borrow_mut() lock.
EXPECTED_WIN_AFTER_LOCK = {"w56", "w57", "w60"}
EXPECTED_WIN_BEFORE_LOCK = {"w45", "w47", "w48", "w50", "w53a", "w53b", "w54"}
EXPECTED_LIN_INLINED = {"l53b", "l54", "l57", "l60"}
EXPECTED_LIN_OUTLINED = {"l45", "l46", "l47", "l48", "l50", "l53a", "l56"}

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
# 1. Instruction-level ChatMessageRequest (tag 70) classifier
# ---------------------------------------------------------------------------

def classify_x86_chat_window(before_insns, lock_insn, after_insns, base: int) -> dict:
    """Classify event.message.len (+0x18) read position relative to RefCell lock."""
    # Identify the base register holding &event by finding the entity_id load: `mov r32, dword ptr [reg + 0x20]`
    ev_reg = None
    for ins in reversed(before_insns):
        m = re.search(r"dword ptr \[(\w+) \+ 0x20\]", ins.op_str)
        if ins.mnemonic == "mov" and m:
            ev_reg = m.group(1)
            break
    require(ev_reg is not None, f"cannot locate entity_id [reg+0x20] load before lock@{lock_insn.address - base:#x}")

    # Track sequential base-pointer offset of ev_reg (e.g., `add r13, 8` in w56/w57/w60)
    # so [r13 + 0x10] before `add r13, 8` (ptr, +0x10) is never confused with
    # [r13 + 0x10] after `add r13, 8` (len, +0x18).
    ev_shift = 0
    len_before = False
    for ins in before_insns:
        if ins.mnemonic == "add" and ins.op_str == f"{ev_reg}, 8":
            ev_shift += 8
            continue
        target_off = 0x18 - ev_shift
        off_tok = f"{target_off:#x}" if target_off >= 10 else str(target_off)
        if (
            ins.mnemonic == "mov"
            and f"[{ev_reg} + {off_tok}]" in ins.op_str
            and not ins.op_str.split(",")[0].strip().endswith("]")
        ):
            len_before = True

    len_after = False
    cap_ptr_reread_xmm = False
    for ins in after_insns[:10]:
        if ins.mnemonic == "add" and ins.op_str == f"{ev_reg}, 8":
            ev_shift += 8
            continue
        target_off = 0x18 - ev_shift
        off_tok = f"{target_off:#x}" if target_off >= 10 else str(target_off)
        if (
            ins.mnemonic == "mov"
            and f"[{ev_reg} + {off_tok}]" in ins.op_str
            and not ins.op_str.split(",")[0].strip().endswith("]")
        ):
            len_after = True
        if ins.mnemonic in ("movdqu", "movupd") and (
            f"[{ev_reg}]" in ins.op_str or f"[{ev_reg} + 8]" in ins.op_str
        ):
            cap_ptr_reread_xmm = True

    inlined_add_event = any(
        ins.mnemonic == "cmp" and "+ 0x50]," in ins.op_str for ins in after_insns[:28]
    )

    if len_before and not len_after:
        timing = "before_lock"
    elif (not len_before) and len_after:
        timing = "after_lock"
    elif len_before and len_after:
        timing = "both_before_and_after"
    else:
        timing = "neither"

    return {
        "lock_rva": hex(lock_insn.address - base),
        "ev_reg": ev_reg,
        "len_before": len_before,
        "len_after": len_after,
        "cap_ptr_reread_xmm": cap_ptr_reread_xmm,
        "add_event_inlined": inlined_add_event,
        "timing": timing,
    }


def classify_arm64_chat_window(before_insns, lock_insn, after_insns) -> dict:
    ev_reg = None
    for ins in reversed(before_insns):
        m = re.search(r"\[(x\d+), #0x20\]", ins.op_str)
        if ins.mnemonic == "ldr" and m:
            ev_reg = m.group(1)
            break
    require(ev_reg is not None, f"arm64: cannot locate [xN, #0x20] load before lock@{lock_insn.address:#x}")

    len_before = any(
        ins.mnemonic == "ldr" and f"[{ev_reg}, #0x18]" in ins.op_str for ins in before_insns
    )
    len_after = any(
        ins.mnemonic == "ldr" and f"[{ev_reg}, #0x18]" in ins.op_str for ins in after_insns[:8]
    )
    inlined_add_event = any(
        "#0x50]" in ins.op_str for ins in after_insns[:14]
    )
    if len_before and not len_after:
        timing = "before_lock"
    elif (not len_before) and len_after:
        timing = "after_lock"
    else:
        timing = "other"

    return {
        "lock_rva": hex(lock_insn.address),
        "ev_reg": ev_reg,
        "len_before": len_before,
        "len_after": len_after,
        "add_event_inlined": inlined_add_event,
        "timing": timing,
    }


def _find_x86_chat_lock(code: list, base: int) -> dict:
    hits = []
    for i, ins in enumerate(code):
        if ins.mnemonic == "mov" and "0x10]" in ins.op_str and "0xffffffffffffffff" in ins.op_str:
            b = code[max(0, i - 20) : i]
            # Trim to the start of the current match-arm block (after any preceding jmp/call/ret)
            cut = 0
            for k, x in enumerate(b):
                if x.mnemonic in ("jmp", "call", "ret"):
                    cut = k + 1
            b = b[cut:]
            if len(b) < 4:
                continue
            a = code[i + 1 : min(len(code), i + 30)]
            bs = " ; ".join(f"{x.mnemonic} {x.op_str}" for x in b)
            as_ = " ; ".join(f"{x.mnemonic} {x.op_str}" for x in a[:14])
            if re.search(r"dword ptr \[\w+ \+ 0x20\]", bs) and re.search(r",\s*0x4[78]\b", bs + " ; " + as_):
                hits.append(classify_x86_chat_window(b, ins, a, base))
    require(len(hits) == 1, f"expected 1 ChatMessageRequest lock site, found {len(hits)}: {hits}")
    return hits[0]


def _scan_pe_remote_locations(pe: win_names.PE) -> list[tuple[int, int]]:
    locs = set()
    for pat in (b"src/graphwar_remote_event_handler.rs", b"src\\graphwar_remote_event_handler.rs"):
        mod_vas = set()
        pos = 0
        while True:
            i = pe.data.find(pat, pos)
            if i < 0:
                break
            va = pe.off2va(i)
            if va:
                mod_vas.add(va)
            pos = i + 1
        if not mod_vas:
            continue
        for sec in pe.sections:
            if sec["name"] in (".rdata", ".data"):
                raw = pe.data[sec["rawptr"] : sec["rawptr"] + sec["rawsize"]]
                for o in range(0, len(raw) - 24, 8):
                    ptr, ln, line, col = struct.unpack_from("<QQII", raw, o)
                    if ptr in mod_vas and ln == len(pat) and 1 <= line <= 2000 and 1 <= col <= 500:
                        locs.add((line, col))
    return sorted(locs)


def inspect_pe_chat(path: Path, is_player: bool = False) -> dict:
    pe = win_names.PE(path)
    base = pe.image_base
    pdata = dict(pe.pdata_funcs())
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    nm = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True, env=ENV)
    up_rva = None
    for line in nm.splitlines():
        if "GraphwarRemoteEventHandler::handle_client_remote_event" in line and "drop_in_place" not in line:
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[1] in ("t", "T"):
                up_rva = int(parts[0], 16) - base
                break
    require(up_rva is not None and up_rva in pdata, f"{path}: missing handle_client_remote_event")
    end = pdata[up_rva]
    code = list(md.disasm(pe.read(base + up_rva, end - up_rva), base + up_rva))
    info = _find_x86_chat_lock(code, base)
    info["up_rva"] = hex(up_rva)
    info["up_size"] = end - up_rva
    m = re.search(rb"rustc/([0-9a-f]{40})", pe.data)
    info["rustc_commit"] = m.group(1).decode() if m else None
    if not is_player:
        locs = _scan_pe_remote_locations(pe)
        info["remote_location_count"] = len(locs)
        info["remote_locations_sha256"] = sha256(repr(locs).encode()).hexdigest()
    return info


def inspect_linux_elf_chat(path: Path, is_player: bool = False) -> dict:
    elf = Elf(path)
    if is_player:
        nm = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True, env=ENV)
        up_va = None
        for line in nm.splitlines():
            if "GraphwarRemoteEventHandler::handle_client_remote_event" in line and "drop_in_place" not in line:
                parts = line.split(None, 2)
                if len(parts) == 3 and parts[1] in ("t", "T"):
                    up_va = int(parts[0], 16)
                    break
        require(up_va is not None, f"{path}: missing handle_client_remote_event")
        frames = dict(elf.fde_table())
        end = frames[up_va]
        code = list(elf.dis(up_va, end - up_va))
        info = _find_x86_chat_lock(code, 0)
        info["up_rva"] = hex(up_va)
        info["up_size"] = end - up_va
        return info

    # Stripped Linux release ELF: locate the unique ChatMessageRequest lock inside handle_client_remote_event
    text = elf.by_name[".text"]
    raw = elf.read(text["addr"], text["size"])
    hits = []
    for m in re.finditer(rb"[\x48\x49]\xc7[\x40-\x47]\x10\xff\xff\xff\xff", raw):
        va = text["addr"] + m.start()
        fn = elf.func_of(va)
        if not fn or fn[0] is None or not (10000 <= fn[1] - fn[0] <= 19000):
            continue
        win_start = max(fn[0], va - 64)
        code = list(elf.dis(win_start, min(fn[1], va + 72) - win_start))
        idx = next((k for k, ins in enumerate(code) if ins.address == va), None)
        if idx is None:
            continue
        b = code[max(0, idx - 14) : idx]
        a = code[idx + 1 : min(len(code), idx + 18)]
        if any(x.mnemonic == "call" for x in b[-8:]):
            continue
        bs = " ; ".join(f"{x.mnemonic} {x.op_str}" for x in b[-12:])
        as_ = " ; ".join(f"{x.mnemonic} {x.op_str}" for x in a[:12])
        if re.search(r"dword ptr \[\w+ \+ 0x20\]", bs) and re.search(r",\s*0x4[78]\b", as_):
            # Distinguish ChatMessageRequest from unrelated handlers by checking +8 or +0x10 load before lock
            if "+ 8]" in bs or "+ 0x10]" in bs:
                res = classify_x86_chat_window(b[-12:], code[idx], a, 0)
                res["up_rva"] = hex(fn[0])
                res["up_size"] = fn[1] - fn[0]
                hits.append(res)
    require(len(hits) == 1, f"{path}: expected 1 Linux ChatMessageRequest lock, found {len(hits)}: {hits}")
    return hits[0]


def _extract_macho_slices(data: bytes) -> list[tuple[str, bytes]]:
    magic = struct.unpack_from(">I", data, 0)[0]
    if magic == 0xCAFEBABE:
        nfat = struct.unpack_from(">I", data, 4)[0]
        out = []
        for i in range(nfat):
            cputype, _, off, sz, _ = struct.unpack_from(">IIIII", data, 8 + i * 20)
            arch = "x86_64" if cputype == 0x01000007 else "arm64"
            out.append((arch, data[off : off + sz]))
        return out
    cputype = struct.unpack_from("<I", data, 4)[0]
    arch = "x86_64" if cputype == 0x01000007 else "arm64"
    return [(arch, data)]


def _inspect_macho_slice(arch: str, blob: bytes) -> dict:
    ncmds = struct.unpack_from("<I", blob, 16)[0]
    pos = 32
    text = None
    symoff = nsyms = stroff = 0
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<II", blob, pos)
        if cmd == 0x19:
            nsects = struct.unpack_from("<I", blob, pos + 64)[0]
            for s in range(nsects):
                o = pos + 72 + 80 * s
                if blob[o : o + 16].split(b"\0", 1)[0] == b"__text":
                    va, tsz, foff = struct.unpack_from("<QQI", blob, o + 32)
                    text = (va, tsz, foff)
        elif cmd == 0x2:
            symoff, nsyms, stroff, _ = struct.unpack_from("<IIII", blob, pos + 8)
        pos += sz
    require(text is not None, "macOS slice missing __text")
    text_addrs = []
    for i in range(nsyms):
        strx, ntype, nsect, _, nval = struct.unpack_from("<IBBHQ", blob, symoff + i * 16)
        if (ntype & 0x0E) == 0x0E and nsect == 1 and nval >= text[0]:
            text_addrs.append((nval, strx))
    text_addrs.sort()
    up = up_end = None
    for idx, (nval, strx) in enumerate(text_addrs):
        end = blob.find(b"\0", stroff + strx)
        name = blob[stroff + strx : end].decode("latin1")
        if "handle_client_remote_event" in name and "drop_in_place" not in name and "drop_glue" not in name:
            up = nval
            up_end = text_addrs[idx + 1][0] if idx + 1 < len(text_addrs) else text[0] + text[1]
            break
    require(up is not None and up_end is not None, f"macOS {arch} missing handle_client_remote_event")
    tva, _, tfoff = text
    raw = blob[tfoff + (up - tva) : tfoff + (up_end - tva)]
    if arch == "x86_64":
        code = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm(raw, up))
        info = _find_x86_chat_lock(code, 0)
    else:
        code = list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(raw, up))
        hits = []
        for i, ins in enumerate(code):
            if (
                ins.mnemonic == "str"
                and "#0x10]" in ins.op_str
                and i > 0
                and code[i - 1].mnemonic == "mov"
                and "#-1" in code[i - 1].op_str
            ):
                b = code[max(0, i - 14) : i]
                a = code[i + 1 : min(len(code), i + 16)]
                if any(x.mnemonic == "bl" for x in b[-8:]):
                    continue
                bs = " ; ".join(f"{x.mnemonic} {x.op_str}" for x in b[-12:])
                as_ = " ; ".join(f"{x.mnemonic} {x.op_str}" for x in a[:12])
                if "#0x20]" in bs and ("#0x45" in as_ or "#0x47" in as_ or "#0x48" in as_):
                    hits.append(classify_arm64_chat_window(b[-12:], ins, a))
        require(len(hits) == 1, f"macOS arm64 expected 1 lock site, found {len(hits)}")
        info = hits[0]
    info["up_rva"] = hex(up)
    info["up_size"] = up_end - up
    return info


def inspect_android_chat(path: Path) -> dict:
    require(file_sha256(path) == ANDROID_SHA256, f"Android SHA256 mismatch: {path}")
    elf = Elf(path)
    nm = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True, env=ENV)
    up_va = None
    for line in nm.splitlines():
        if "GraphwarRemoteEventHandler::handle_client_remote_event" in line and "drop_in_place" not in line:
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[1] in ("t", "T"):
                up_va = int(parts[0], 16)
                break
    require(up_va is not None, "Android missing handle_client_remote_event")
    frames = dict(elf.fde_table())
    end = frames[up_va]
    code = list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(elf.read(up_va, end - up_va), up_va))
    hits = []
    for i, ins in enumerate(code):
        if (
            ins.mnemonic == "str"
            and "#0x10]" in ins.op_str
            and i > 0
            and code[i - 1].mnemonic == "mov"
            and "#-1" in code[i - 1].op_str
        ):
            b = code[max(0, i - 14) : i]
            a = code[i + 1 : min(len(code), i + 16)]
            if any(x.mnemonic == "bl" for x in b[-8:]):
                continue
            bs = " ; ".join(f"{x.mnemonic} {x.op_str}" for x in b[-12:])
            as_ = " ; ".join(f"{x.mnemonic} {x.op_str}" for x in a[:12])
            if "#0x20]" in bs and ("#0x45" in as_ or "#0x47" in as_ or "#0x48" in as_):
                hits.append(classify_arm64_chat_window(b[-12:], ins, a))
    require(len(hits) == 1, f"Android expected 1 lock site, found {len(hits)}")
    info = hits[0]
    info["up_rva"] = hex(up_va)
    info["up_size"] = end - up_va
    return info


# ---------------------------------------------------------------------------
# 2. Full 41-slice verification
# ---------------------------------------------------------------------------

def verify_history_summary(records: dict[str, dict]) -> dict:
    require(len(records) == 41, f"expected 41 original slices, got {len(records)}")
    before = sorted(k for k, v in records.items() if v["timing"] == "before_lock")
    after = sorted(k for k, v in records.items() if v["timing"] == "after_lock")
    other = sorted(k for k, v in records.items() if v["timing"] not in ("before_lock", "after_lock"))
    require(not other, f"unexpected timing classes: {other}")
    require(set(after) == EXPECTED_WIN_AFTER_LOCK, f"unexpected after_lock slices: {after}")
    require(len(before) == 38 and len(after) == 3, f"expected 38 before / 3 after, got {len(before)}/{len(after)}")

    # Verify Windows 2.0.53a..2.0.60 invariant: identical rustc 1.96.0 + identical 171 panic Locations
    win_196 = ("w53a", "w53b", "w54", "w56", "w57", "w60")
    loc_hashes = set()
    for tag in win_196:
        rec = records[tag]
        require(rec["rustc_commit"] == RUSTC_196, f"{tag}: expected rustc {RUSTC_196}, got {rec['rustc_commit']}")
        require(rec["remote_location_count"] == 171, f"{tag}: expected 171 locations, got {rec['remote_location_count']}")
        loc_hashes.add(rec["remote_locations_sha256"])
        expected_inlined = tag in EXPECTED_WIN_AFTER_LOCK
        require(rec["add_event_inlined"] == expected_inlined,
                f"{tag}: add_event_inlined={rec['add_event_inlined']} != {expected_inlined}")
    require(len(loc_hashes) == 1, f"Windows w53a..w60 remote_event_handler panic Locations diverged: {loc_hashes}")

    # Verify Windows early 2.0.45..2.0.50: rustc 1.79/1.80, 167 locations, outlined add_event, before_lock
    for tag in ("w45", "w47", "w48", "w50"):
        rec = records[tag]
        require(rec["rustc_commit"] == RUSTC_EARLY, f"{tag}: expected early rustc")
        require(rec["remote_location_count"] == 167, f"{tag}: expected 167 locations, got {rec['remote_location_count']}")
        require(not rec["add_event_inlined"] and rec["timing"] == "before_lock", f"{tag}: unexpected early Win profile")

    # Verify Linux toggle: add_event inlining toggled l54(T) -> l56(F) -> l57(T) while ALL 11 kept before_lock
    for tag in EXPECTED_LIN_INLINED:
        require(records[tag]["add_event_inlined"] and records[tag]["timing"] == "before_lock", f"{tag}: Linux inlined mismatch")
    for tag in EXPECTED_LIN_OUTLINED:
        require((not records[tag]["add_event_inlined"]) and records[tag]["timing"] == "before_lock", f"{tag}: Linux outlined mismatch")

    return {
        "total_slices": len(records),
        "before_lock_count": len(before),
        "after_lock_count": len(after),
        "after_lock_slices": after,
        "win_196_invariant_locations": 171,
        "win_196_locations_sha256": next(iter(loc_hashes)),
    }


def check_history(ref_dir: Path) -> tuple[dict[str, dict], dict]:
    hist_base = ref_dir / "steam/history"
    records: dict[str, dict] = {}
    for tag, row in releases().items():
        path = release_path(row, RUST, hist_base)
        require(path.is_file(), f"missing historical binary {tag}: {path}")
        require(file_sha256(path) == row["rust_sha256"], f"{tag}: sha256 mismatch")
        if row["os"] == "windows":
            records[tag] = inspect_pe_chat(path, is_player=False)
        elif row["os"] == "linux":
            records[tag] = inspect_linux_elf_chat(path, is_player=False)
        elif row["os"] == "macos":
            for arch, blob in _extract_macho_slices(path.read_bytes()):
                records[f"{tag}/{arch}"] = _inspect_macho_slice(arch, blob)
    android_path = ref_dir / "steam/android-2.0.60/libgraphwarrust.so"
    records["a60/arm64"] = inspect_android_chat(android_path)
    summary = verify_history_summary(records)
    return records, summary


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


def run_negative_controls(records: dict[str, dict]) -> None:
    # 1) Flip w54 from before_lock -> after_lock
    mut1 = {k: dict(v) for k, v in records.items()}
    mut1["w54"]["timing"] = "after_lock"
    expect_rejected("flip_w54_after_lock", verify_history_summary, mut1)

    # 2) Flip w60 from after_lock -> before_lock
    mut2 = {k: dict(v) for k, v in records.items()}
    mut2["w60"]["timing"] = "before_lock"
    expect_rejected("flip_w60_before_lock", verify_history_summary, mut2)

    # 3) Tamper w56 panic::Location digest (claiming source changed between w54 and w56)
    mut3 = {k: dict(v) for k, v in records.items()}
    mut3["w56"]["remote_locations_sha256"] = "0" * 64
    expect_rejected("tamper_w56_locations_sha", verify_history_summary, mut3)

    # 4) Tamper add_event_inlined flag on w56
    mut4 = {k: dict(v) for k, v in records.items()}
    mut4["w56"]["add_event_inlined"] = False
    expect_rejected("tamper_w56_inlined", verify_history_summary, mut4)

    # 5) Drop one slice from the 41-slice census
    mut5 = {k: dict(v) for k, v in records.items() if k != "a60/arm64"}
    expect_rejected("drop_android_slice", verify_history_summary, mut5)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref-dir", type=Path, help="Read-only .reference directory (auto-resolved if omitted)")
    ap.add_argument("--check-history", action="store_true", help="Audit all 41 original release slices")
    ap.add_argument("--check-player-dll", type=Path, help="Inspect rebuilt Windows player DLL chat arm")
    ap.add_argument("--check-player-so", type=Path, help="Inspect rebuilt Linux player ELF chat arm")
    ap.add_argument("--negative", action="store_true", help="Run tamper rejection controls (requires --check-history)")
    ap.add_argument("--json", type=Path, help="Optional JSON report output path")
    args = ap.parse_args()
    if not (args.check_history or args.check_player_dll or args.check_player_so):
        ap.error("select at least one of --check-history, --check-player-dll, --check-player-so")
    if args.negative and not args.check_history:
        ap.error("--negative requires --check-history")

    report = {}
    if args.check_history:
        ref_dir = resolve_ref_dir(args.ref_dir)
        records, summary = check_history(ref_dir)
        report["history"] = {"summary": summary, "slices": records}
        print(
            f"PASS --check-history ({summary['total_slices']} slices: "
            f"{summary['before_lock_count']} before_lock, {summary['after_lock_count']} after_lock={summary['after_lock_slices']}; "
            f"w53a..w60 invariant {summary['win_196_invariant_locations']} locations sha={summary['win_196_locations_sha256'][:12]})"
        )
        for tag in ("w45", "w50", "w53a", "w54", "w56", "w57", "w60", "l54", "l56", "l60", "m60/x86_64", "m60/arm64", "a60/arm64"):
            r = records[tag]
            print(f"  {tag:10s}: timing={r['timing']:11s} add_event_inlined={str(r['add_event_inlined']):5s} "
                  f"lock={r['lock_rva']} up_size={r['up_size']}")
        if args.negative:
            run_negative_controls(records)
            report["negative"] = "PASS"
            print("PASS --negative (5 tamper controls rejected)")
    if args.check_player_dll:
        dll_info = inspect_pe_chat(args.check_player_dll.resolve(strict=True), is_player=True)
        report["player_dll"] = dll_info
        print(f"PLAYER DLL {args.check_player_dll}: {dll_info}")
    if args.check_player_so:
        so_info = inspect_linux_elf_chat(args.check_player_so.resolve(strict=True), is_player=True)
        report["player_so"] = so_info
        print(f"PLAYER SO  {args.check_player_so}: {so_info}")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
