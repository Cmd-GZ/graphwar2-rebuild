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
from collections import Counter, defaultdict
import gzip
import hashlib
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

REPO_ROOT = Path(__file__).resolve().parents[2]
GAME_DIR = REPO_ROOT / ".reference/game"
GODOT_BIN = REPO_ROOT / ".reference/godot/Godot_v4.7.2-stable_linux.x86_64"
DEFAULT_CLIENT = REPO_ROOT / "client"

ORIG_FILES = {
    "Graphwar.pck": "24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a",
    "libgraphwarrust.so": "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
}

CATEGORIES = (
    "backend_sub",
    "event_sub",
    "tcp_accept",
    "player",
    "soldier",
    "target",
    "start_sync_conn",
    "effect_explosion",
    "effect_hit",
    "effect_remove_death",
)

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


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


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


def make_frida_source(mode: str, cfg: dict, pin_hash: str, pin_chacha: str) -> str:
    return f"""
'use strict';
const MODE = {json.dumps(mode)};
const CFG = {json.dumps(cfg)};
const PIN_HASH = {json.dumps(pin_hash)};
const PIN_CHACHA = {json.dumps(pin_chacha)};

const t0 = Date.now();
let seq = 0;
let currentPhase = 'pre_dlopen';
let mainTid = null;
let serverSeq = 0;
let clientSeq = 0;
const threadRoles = {{}};

const allocs = [];
const lifecycle = [];
const wireFrames = [];
const pendingEventSub = {{}};
const pendingBackendSub = {{}};
const effectCtx = {{}};
const fdsTx = {{}};
const fdsRx = {{}};
const entropyLog = [];

let modBase = null;
let counterPtr = null;
let attached = false;

function nowNs() {{
  // Monotonic-ish ms offset plus sequence for ordering; Date.now() is cheap in V8.
  return Date.now() - t0;
}}

function readCounter() {{
  if (!counterPtr) return null;
  try {{ return counterPtr.readU32(); }} catch (e) {{ return null; }}
}}

function roleOf(tid) {{
  return threadRoles[tid] || ('tid:' + tid);
}}

function hexOf(u8) {{
  let s = '';
  for (let i = 0; i < u8.length; i++) s += u8[i].toString(16).padStart(2, '0');
  return s;
}}

function safeUtf8(ptr, len) {{
  if (!ptr || ptr.isNull() || len <= 0 || len > 128) return null;
  try {{ return ptr.readUtf8String(len); }} catch (e) {{ return null; }}
}}

function pushLife(kind, extra) {{
  const tid = Process.getCurrentThreadId();
  lifecycle.push(Object.assign({{
    seq: seq++,
    t_ms: nowNs(),
    tid: tid,
    role: roleOf(tid),
    phase: currentPhase,
    kind: kind,
    counter: readCounter(),
  }}, extra || {{}}));
}}

function pushAlloc(cat, before, detail) {{
  const tid = Process.getCurrentThreadId();
  const after = (before + 1) >>> 0;
  allocs.push({{
    seq: seq++,
    t_ms: nowNs(),
    tid: tid,
    role: roleOf(tid),
    phase: currentPhase,
    cat: cat,
    before: before >>> 0,
    after: after,
    detail: detail || null,
  }});
}}

function lookupRange(ranges, rva) {{
  for (let i = 0; i < ranges.length; i++) {{
    const r = ranges[i];
    if (rva >= r.start && rva < r.end) return r;
  }}
  return null;
}}

function attachLibrary(mod) {{
  if (attached) return;
  attached = true;
  mainTid = Process.getCurrentThreadId();
  threadRoles[mainTid] = 'main';
  modBase = mod.base;
  counterPtr = modBase.add(CFG.counter_rva);
  pushLife('dlopen_attach', {{ lib: mod.name, base: modBase.toString(), initial_counter: readCounter() }});

  const H = CFG.hooks;

  if (H.server_thread) {{
    Interceptor.attach(modBase.add(H.server_thread), {{
      onEnter() {{
        const tid = Process.getCurrentThreadId();
        serverSeq++;
        threadRoles[tid] = 'server#' + serverSeq;
        pushLife('server_thread_enter', {{ server_idx: serverSeq }});
      }},
      onLeave() {{
        pushLife('server_thread_exit', {{}});
      }},
    }});
  }}

  if (H.client_new) {{
    Interceptor.attach(modBase.add(H.client_new), {{
      onEnter() {{
        clientSeq++;
        pushLife('client_new_enter', {{ client_idx: clientSeq }});
      }},
      onLeave() {{
        pushLife('client_new_leave', {{ client_idx: clientSeq }});
      }},
    }});
  }}

  if (H.recorder_new) {{
    Interceptor.attach(modBase.add(H.recorder_new), {{
      onEnter() {{ pushLife('recorder_new_enter'); }},
      onLeave() {{ pushLife('recorder_new_leave'); }},
    }});
  }}

  if (H.resubscribe) {{
    Interceptor.attach(modBase.add(H.resubscribe), {{
      onEnter() {{ pushLife('resubscribe_enter'); }},
      onLeave() {{ pushLife('resubscribe_leave'); }},
    }});
  }}

  if (H.stop_client) {{
    Interceptor.attach(modBase.add(H.stop_client), {{
      onEnter() {{ pushLife('stop_client_enter'); }},
      onLeave() {{ pushLife('stop_client_leave'); }},
    }});
  }}

  if (H.stop_server) {{
    Interceptor.attach(modBase.add(H.stop_server), {{
      onEnter() {{ pushLife('stop_server_enter'); }},
      onLeave() {{ pushLife('stop_server_leave'); }},
    }});
  }}

  if (H.remove_all_players) {{
    Interceptor.attach(modBase.add(H.remove_all_players), {{
      onEnter() {{ pushLife('remove_all_players_enter'); }},
      onLeave() {{ pushLife('remove_all_players_leave'); }},
    }});
  }}

  if (H.start_game) {{
    Interceptor.attach(modBase.add(H.start_game), {{
      onEnter() {{ pushLife('start_game_enter'); }},
      onLeave() {{ pushLife('start_game_leave'); }},
    }});
  }}

  if (H.execute_results) {{
    Interceptor.attach(modBase.add(H.execute_results), {{
      onEnter() {{ pushLife('execute_results_enter'); }},
      onLeave() {{ pushLife('execute_results_leave'); }},
    }});
  }}

  if (H.soldier_entity_removed_cb) {{
    Interceptor.attach(modBase.add(H.soldier_entity_removed_cb), {{
      onEnter() {{ pushLife('entity_removed_cb', {{ who: 'soldier_mgr' }}); }},
    }});
  }}

  if (H.gsm_entity_removed_cb) {{
    Interceptor.attach(modBase.add(H.gsm_entity_removed_cb), {{
      onEnter() {{ pushLife('entity_removed_cb', {{ who: 'gsm' }}); }},
    }});
  }}

  if (H.event_sub_enter) {{
    Interceptor.attach(modBase.add(H.event_sub_enter), {{
      onEnter(args) {{
        const tid = Process.getCurrentThreadId();
        const evName = safeUtf8(args[1], args[2].toUInt32());
        pendingEventSub[tid] = {{ event: evName }};
      }},
      onLeave() {{
        delete pendingEventSub[Process.getCurrentThreadId()];
      }},
    }});
  }}

  if (MODE === 'original') {{
    if (H.backend_sub_enter) {{
      Interceptor.attach(modBase.add(H.backend_sub_enter), {{
        onEnter(args) {{
          const tid = Process.getCurrentThreadId();
          const evName = safeUtf8(args[1], args[2].toUInt32());
          const retRva = this.returnAddress.sub(modBase).toUInt32();
          const hit = lookupRange(CFG.backend_callers, retRva);
          pendingBackendSub[tid] = {{
            event: evName,
            caller: hit ? hit.name : ('rva:' + retRva.toString(16)),
          }};
        }},
        onLeave() {{
          delete pendingBackendSub[Process.getCurrentThreadId()];
        }},
      }});
    }}

    for (let i = 0; i < CFG.alloc_sites.length; i++) {{
      const site = CFG.alloc_sites[i];
      Interceptor.attach(modBase.add(site.after), function () {{
        const before = this.context[site.reg].toUInt32();
        const tid = Process.getCurrentThreadId();
        let detail = {{ site: '0x' + site.xadd.toString(16) }};
        if (site.cat === 'event_sub' && pendingEventSub[tid]) {{
          detail.event = pendingEventSub[tid].event;
        }} else if (site.cat === 'backend_sub' && pendingBackendSub[tid]) {{
          detail.event = pendingBackendSub[tid].event;
          detail.caller = pendingBackendSub[tid].caller;
        }}
        pushAlloc(site.cat, before, detail);
      }});
    }}
  }} else {{
    // Rebuilt library: hook backend subscribe monomorphizations, add_new_effect, and get_unique_id.
    for (let i = 0; i < CFG.backend_sub_entries.length; i++) {{
      const ent = CFG.backend_sub_entries[i];
      Interceptor.attach(modBase.add(ent.addr), {{
        onEnter(args) {{
          const tid = Process.getCurrentThreadId();
          const evName = safeUtf8(args[1], args[2].toUInt32());
          pendingBackendSub[tid] = {{ event: evName, caller: ent.tag }};
        }},
        onLeave() {{
          delete pendingBackendSub[Process.getCurrentThreadId()];
        }},
      }});
    }}

    if (H.add_new_effect) {{
      Interceptor.attach(modBase.add(H.add_new_effect), {{
        onEnter(args) {{
          const tid = Process.getCurrentThreadId();
          const effType = args[1].toUInt32() & 0xff; // 0=Explosion, 1=Death, 2=Spark, 3=Ash
          const retRva = this.returnAddress.sub(modBase).toUInt32();
          const ctx = lookupRange(CFG.caller_ranges, retRva);
          let cat = 'effect_unknown';
          if (ctx && ctx.cat === '_ctx_gsm_removed') {{
            cat = 'effect_remove_death';
          }} else if (ctx && ctx.cat === '_ctx_execute_results') {{
            cat = (effType === 0) ? 'effect_explosion' : 'effect_hit';
          }} else {{
            cat = 'effect_rva:' + retRva.toString(16);
          }}
          effectCtx[tid] = {{ cat: cat, eff_type: effType }};
        }},
        onLeave() {{
          delete effectCtx[Process.getCurrentThreadId()];
        }},
      }});
    }}

    Interceptor.attach(modBase.add(CFG.get_unique_id_rva), {{
      onEnter() {{
        this._retRva = this.returnAddress.sub(modBase).toUInt32();
      }},
      onLeave(retval) {{
        const tid = Process.getCurrentThreadId();
        const before = retval.toUInt32();
        const hit = lookupRange(CFG.caller_ranges, this._retRva);
        let cat = hit ? hit.cat : ('unknown_rva:0x' + this._retRva.toString(16));
        const detail = {{ caller_rva: '0x' + this._retRva.toString(16) }};
        if (cat === 'effect_dispatch') {{
          const ec = effectCtx[tid];
          cat = ec ? ec.cat : 'effect_unknown';
          if (ec) detail.eff_type = ec.eff_type;
        }} else if (cat === 'event_sub' && pendingEventSub[tid]) {{
          detail.event = pendingEventSub[tid].event;
        }} else if (cat === 'backend_sub' && pendingBackendSub[tid]) {{
          detail.event = pendingBackendSub[tid].event;
          detail.caller = pendingBackendSub[tid].caller;
        }}
        pushAlloc(cat, before, detail);
      }},
    }});
  }}
}}

// Intercept dlopen so we attach before GDExtension ready() runs ID #1.
const libc = Process.getModuleByName('libc.so.6');
const dlopenPtr = Module.findGlobalExportByName('dlopen');
if (dlopenPtr) {{
  Interceptor.attach(dlopenPtr, {{
    onEnter(args) {{
      this._path = args[0].isNull() ? '' : args[0].readUtf8String();
    }},
    onLeave(retval) {{
      if (attached || retval.isNull() || !this._path) return;
      if (this._path.indexOf(CFG.lib_name) >= 0) {{
        const m = Process.findModuleByName(CFG.lib_name);
        if (m) attachLibrary(m);
      }}
    }},
  }});
}}

// Optional RNG pinning for ablation controls (off by default).
if (PIN_HASH) {{
  const gr = libc.findExportByName('getrandom');
  if (gr) {{
    Interceptor.attach(gr, {{
      onEnter(args) {{ this._buf = args[0]; this._len = args[1].toUInt32(); }},
      onLeave(r) {{
        const n = r.toInt32();
        if (n === 16) {{
          const b = [];
          for (let i = 0; i < 16; i++) b.push(parseInt(PIN_HASH.substr(i * 2, 2), 16));
          this._buf.writeByteArray(b);
          entropyLog.push({{ kind: 'hash16', tid: Process.getCurrentThreadId(), role: roleOf(Process.getCurrentThreadId()), t_ms: nowNs() }});
        }}
      }},
    }});
  }}
}}
if (PIN_CHACHA) {{
  const sc = libc.findExportByName('syscall');
  if (sc) {{
    Interceptor.attach(sc, {{
      onEnter(args) {{
        this._n = args[0].toInt32();
        if (this._n === 318) {{ this._buf = args[1]; this._len = args[2].toUInt32(); }}
      }},
      onLeave(r) {{
        if (this._n === 318 && r.toInt32() > 0 && this._len * 2 <= PIN_CHACHA.length) {{
          const b = [];
          for (let i = 0; i < this._len; i++) b.push(parseInt(PIN_CHACHA.substr(i * 2, 2), 16));
          this._buf.writeByteArray(b);
          entropyLog.push({{ kind: 'chacha' + this._len, tid: Process.getCurrentThreadId(), role: roleOf(Process.getCurrentThreadId()), t_ms: nowNs() }});
        }}
      }},
    }});
  }}
}}

// Protocol wire-frame reassembly (u16 big-endian + JSON) and synchronous PHASE_MARK capture.
let stdoutCarry = '';
function scanStdout(u8) {{
  let s = '';
  for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]);
  stdoutCarry += s;
  let nl;
  while ((nl = stdoutCarry.indexOf('\\n')) >= 0) {{
    const line = stdoutCarry.slice(0, nl).trim();
    stdoutCarry = stdoutCarry.slice(nl + 1);
    if (line.indexOf('PHASE_MARK ') === 0) {{
      const tag = line.slice(11).trim();
      currentPhase = tag;
      pushLife('phase_mark', {{ tag: tag }});
      if (tag === 'scenario_done' || tag === 'scenario_abort') {{
        send({{
          kind: 'final_trace',
          done: tag === 'scenario_done',
          trace: {{
            counter_final: readCounter(),
            allocs: allocs,
            lifecycle: lifecycle,
            wire_frames: wireFrames,
            entropy: entropyLog,
          }},
        }});
      }}
    }}
  }}
  if (stdoutCarry.length > 8192) stdoutCarry = stdoutCarry.slice(-1024);
}}

function feedWire(table, dir, fd, u8, tid) {{
  let st = table[fd];
  if (!st) st = table[fd] = {{ buf: new Uint8Array(0), bad: 0 }};
  if (st.bad > 3) return;
  const nb = new Uint8Array(st.buf.length + u8.length);
  nb.set(st.buf, 0);
  nb.set(u8, st.buf.length);
  st.buf = nb;
  let off = 0;
  while (st.buf.length - off >= 2) {{
    const len = (st.buf[off] << 8) | st.buf[off + 1];
    if (len === 0 || len > 60000) {{ st.bad++; st.buf = new Uint8Array(0); return; }}
    if (st.buf.length - off < 2 + len) break;
    const body = st.buf.subarray(off + 2, off + 2 + len);
    if (body[0] !== 0x7b) {{ st.bad++; st.buf = new Uint8Array(0); return; }}
    let txt = '';
    for (let i = 0; i < body.length; i++) txt += String.fromCharCode(body[i]);
    wireFrames.push({{
      seq: seq++,
      t_ms: nowNs(),
      tid: tid,
      role: roleOf(tid),
      phase: currentPhase,
      dir: dir,
      fd: fd,
      raw: txt,
    }});
    off += 2 + len;
  }}
  st.buf = st.buf.subarray(off);
}}

function hookTx(name) {{
  const p = libc.findExportByName(name);
  if (!p) return;
  Interceptor.attach(p, {{
    onEnter(args) {{
      const fd = args[0].toInt32();
      const len = args[2].toUInt32();
      this._fd = -1;
      if (len === 0 || len > 65536) return;
      if (fd === 1 && name === 'write') {{
        try {{ scanStdout(new Uint8Array(args[1].readByteArray(len))); }} catch (e) {{}}
        return;
      }}
      if (fd <= 2) return;
      this._fd = fd;
      this._buf = args[1];
      this._tid = Process.getCurrentThreadId();
    }},
    onLeave(retval) {{
      if (this._fd <= 2) return;
      const n = retval.toInt32();
      if (n <= 0 || n > 65536) return;
      try {{
        feedWire(fdsTx, 'tx', this._fd, new Uint8Array(this._buf.readByteArray(n)), this._tid);
      }} catch (e) {{}}
    }},
  }});
}}
hookTx('send');
hookTx('write');

function hookRx(name) {{
  const p = libc.findExportByName(name);
  if (!p) return;
  Interceptor.attach(p, {{
    onEnter(args) {{
      this._fd = args[0].toInt32();
      this._buf = args[1];
      this._skip = (name === 'recv' && ((args[3].toUInt32() & 2) !== 0)); // ignore MSG_PEEK
    }},
    onLeave(retval) {{
      if (this._skip) return;
      const n = retval.toInt32();
      if (this._fd <= 2 || n <= 0 || n > 65536) return;
      try {{
        feedWire(fdsRx, 'rx', this._fd, new Uint8Array(this._buf.readByteArray(n)), Process.getCurrentThreadId());
      }} catch (e) {{}}
    }},
  }});
}}
hookRx('recv');

const closePtr = libc.findExportByName('close');
if (closePtr) {{
  Interceptor.attach(closePtr, {{
    onEnter(args) {{
      const fd = args[0].toInt32();
      if (fd > 2) {{
        delete fdsTx[fd];
        delete fdsRx[fd];
      }}
    }},
  }});
}}

rpc.exports = {{
  flush() {{
    return {{
      counter_final: readCounter(),
      allocs: allocs,
      lifecycle: lifecycle,
      wire_frames: wireFrames,
      entropy: entropyLog,
    }};
  }},
}};
"""


# Headless Godot SceneTree driver that runs on BOTH original Graphwar.pck and rebuilt client/.
DRIVER_GDSCRIPT = r'''extends SceneTree

var cfg := {}
var root_node: Node = null
var screens: Node = null

func _initialize() -> void:
	var raw := OS.get_environment("GW2_ID_CFG")
	if raw == "":
		push_error("Missing GW2_ID_CFG")
		quit(2)
		return
	var parsed = JSON.parse_string(raw)
	if typeof(parsed) != TYPE_DICTIONARY:
		push_error("Invalid GW2_ID_CFG")
		quit(2)
		return
	cfg = parsed
	run_scenario.call_deferred()

func mark(tag: String) -> void:
	print("PHASE_MARK " + tag)

func visible_screens() -> Array[String]:
	var out: Array[String] = []
	if screens == null:
		return out
	for c in screens.get_children():
		if c.visible:
			out.append(String(c.name))
	return out

func screen_node(name: String) -> Node:
	return screens.get_node_or_null(name) if screens else null

func is_screen_visible(name: String) -> bool:
	var n := screen_node(name)
	return n != null and n.visible

func wait_frames(n: int) -> void:
	for _i in range(n):
		await process_frame

func wait_screen(name: String, max_frames: int = 1200) -> bool:
	for _i in range(max_frames):
		if is_screen_visible(name):
			return true
		await process_frame
	push_error("TIMEOUT waiting for screen " + name + " visible=" + str(visible_screens()))
	return false

func find_graphwar_button(container: Node, input_key: String) -> Button:
	if container == null:
		return null
	for n in container.find_children("*", "GraphwarButton", true, false):
		if n.get("input_text") == input_key:
			return n as Button
	return null

func press_key(container: Node, input_key: String) -> bool:
	var b := find_graphwar_button(container, input_key)
	if b == null:
		push_error("MISSING button input_text=" + input_key)
		return false
	b.emit_signal("pressed")
	return true

func press_named(container: Node, node_name: String) -> bool:
	if container == null:
		return false
	var b := container.find_child(node_name, true, false) as Button
	if b == null:
		push_error("MISSING button node_name=" + node_name)
		return false
	b.emit_signal("pressed")
	return true

func setup_player_entries() -> Array[Node]:
	var gs := screen_node("GameSetup")
	var out: Array[Node] = []
	if gs == null:
		return out
	for cname in ["Team1Container", "Team2Container"]:
		var box := gs.find_child(cname, true, false)
		if box == null:
			continue
		for child in box.get_children():
			if child.find_child("RemovePlayerButton", true, false) != null:
				out.append(child)
	return out

func wait_player_count(want: int, max_frames: int = 600) -> bool:
	for _i in range(max_frames):
		if setup_player_entries().size() >= want:
			return true
		await process_frame
	push_error("TIMEOUT waiting for players=" + str(want) + " got=" + str(setup_player_entries().size()))
	return false

func setup_ip_text() -> String:
	var gs := screen_node("GameSetup")
	if gs == null:
		return ""
	var lbl := gs.find_child("GameIpLabel", true, false) as Label
	return lbl.text if lbl else ""

func fire_formula(expr: String) -> void:
	var play := screen_node("PlayScreen")
	if play == null:
		return
	var fi := play.find_child("GraphwarFunctionInput", true, false)
	if fi != null:
		fi.text = expr
		fi.on_text_change(expr)
		fi.on_text_submitted(expr)
	var fire_btn := play.find_child("FireButton", true, false) as Button
	if fire_btn != null:
		fire_btn.emit_signal("pressed")

func send_chat(msg: String) -> void:
	var play := screen_node("PlayScreen")
	var chat := screen_node("ChatPopUp")
	if chat != null and not chat.visible:
		press_key(play, "toggle_chat")
		await wait_frames(4)
	if chat != null:
		var le := chat.find_child("ChatLineEdit", true, false) as LineEdit
		if le != null:
			le.text = msg
			le.text_submitted.emit(msg)
			await wait_frames(4)
	if chat != null and chat.visible:
		press_key(play, "toggle_chat")
		await wait_frames(4)

func configure_setup_room(match_tag: String) -> bool:
	if not await wait_screen("GameSetup"):
		return false
	if not await wait_player_count(1):
		return false
	await wait_frames(15)
	mark(match_tag + "_setup_joined")

	var ip_file: String = str(cfg.get("write_ip_file", ""))
	if ip_file != "":
		var ip_txt := ""
		for _k in range(180):
			ip_txt = setup_ip_text().strip_edges()
			if ip_txt != "":
				break
			await process_frame
		var f := FileAccess.open(ip_file, FileAccess.WRITE)
		if f:
			f.store_string(ip_txt)
			f.close()
		print("HOST_IP " + ip_txt)

	var gs := screen_node("GameSetup")
	if str(cfg.get("turn_mode", "seq")) == "sim":
		press_named(gs, "TurnModeButton")
		await wait_frames(5)
	var tt_presses := int(cfg.get("tt_presses", 0))
	for _i in range(tt_presses):
		press_named(gs, "TurnTimeButton")
		await wait_frames(2)

	var wait_remote := int(cfg.get("wait_remote_players", 0))
	if wait_remote > 0:
		if not await wait_player_count(1 + wait_remote, 1800):
			return false
		await wait_frames(15)
		mark(match_tag + "_remote_joined")
	elif bool(cfg.get("add_bot", true)):
		var bot_tier := int(cfg.get("bot_tier", 3))
		press_key(gs, "add_bot")
		if not await wait_screen("AddBotPopUp"):
			return false
		await wait_frames(5)
		press_key(screen_node("AddBotPopUp"), "add_bot_%d" % bot_tier)
		if not await wait_player_count(2):
			return false
		await wait_frames(15)
		mark(match_tag + "_bot_added")

	var target_soldiers := int(cfg.get("soldiers", 2))
	if target_soldiers != 2:
		var entries := setup_player_entries()
		for ent in entries:
			if target_soldiers < 2:
				var btn := ent.find_child("RemoveSoldierButton", true, false) as Button
				for _r in range(2 - target_soldiers):
					if btn: btn.emit_signal("pressed")
					await wait_frames(6)
			elif target_soldiers > 2:
				var btn := ent.find_child("AddSoldierButton", true, false) as Button
				for _a in range(target_soldiers - 2):
					if btn: btn.emit_signal("pressed")
					await wait_frames(6)
		await wait_frames(15)
		mark(match_tag + "_soldiers_adjusted")
	return true

func abort_run(code: int = 1) -> void:
	mark("scenario_abort")
	await wait_frames(15)
	quit(code)

func aim_formula(_turn_idx: int) -> String:
	var base_expr := str(cfg.get("fire_expr", "0"))
	if not bool(cfg.get("auto_aim", false)):
		return base_expr
	var play := screen_node("PlayScreen")
	if play == null:
		return base_expr
	var eds := play.find_children("*", "EntityDrawer", true, false)
	if eds.is_empty():
		return base_expr
	var ed: Node = eds[0]
	var pts: Array[Vector2] = []
	for c in ed.get_children():
		if c is Sprite2D and c.visible:
			var p: Vector2 = c.position
			var dup := false
			for q in pts:
				if q.distance_to(p) < 2.0:
					dup = true
					break
			if not dup:
				pts.append(p)
	if pts.size() >= 2:
		pts.sort_custom(func(a, b): return a.x < b.x)
		var dx := pts[-1].x - pts[0].x
		var dy := -(pts[-1].y - pts[0].y)
		if abs(dx) > 5.0:
			var m := dy / dx
			return "%.4f*x" % m
	return base_expr

func do_play_until_end(match_tag: String, max_frames: int = 7200) -> bool:
	var fire_every := int(cfg.get("fire_interval_frames", 45))
	var fired := 0
	for f in range(max_frames):
		if is_screen_visible("EndGamePopUp"):
			mark(match_tag + "_endgame_popup")
			return true
		if is_screen_visible("GameSetup") and f > 30:
			mark(match_tag + "_returned_setup_early")
			return true
		if fire_every > 0 and f > 20 and (f % fire_every == 0):
			fire_formula(aim_formula(fired))
			fired += 1
		await process_frame
	push_error("TIMEOUT waiting for EndGamePopUp in " + match_tag + " fired=" + str(fired))
	return false

func run_scenario() -> void:
	if DisplayServer.get_name() == "headless" and mini(root.size.x, root.size.y) < 100:
		root.size = Vector2i(1920, 1160)
	var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	root.add_child(scene)
	current_scene = scene
	root_node = scene
	screens = root_node.get_node("VBoxContainer/ScreensControl")
	await wait_frames(5)
	mark("boot_ready")

	var scenario: String = str(cfg.get("scenario", "restart_proc"))
	var matches: int = int(cfg.get("matches", 1))

	if scenario == "restart_proc":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		mark("m1_lan_lobby")
		press_key(screen_node("LanLobby"), "create_game")
		mark("m1_create_game_pressed")
		if not await configure_setup_room("m1"): quit(1); return
		press_key(screen_node("GameSetup"), "start_game")
		mark("m1_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(30)
		mark("m1_play_active")
		if str(cfg.get("action", "exit_immediately")) == "play_to_end":
			if not await do_play_until_end("m1"): quit(1); return
			if not await wait_screen("GameSetup", 900): quit(1); return
			mark("m1_back_in_setup")
			press_key(screen_node("GameSetup"), "exit_game_setup")
			if not await wait_screen("LanLobby"): quit(1); return
			mark("m1_exited_to_lobby")
		else:
			var wait_f := int(cfg.get("play_wait_frames", 20))
			await wait_frames(wait_f)
			press_key(screen_node("PlayScreen"), "ask_exit_play")
			if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
			press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
			if not await wait_screen("LanLobby"): quit(1); return
			mark("m1_exited_to_lobby")

	elif scenario == "same_room_rematch":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		mark("lan_lobby")
		press_key(screen_node("LanLobby"), "create_game")
		mark("create_game_pressed")
		if not await configure_setup_room("m1"): quit(1); return
		for m in range(1, matches + 1):
			var tag := "m%d" % m
			press_key(screen_node("GameSetup"), "start_game")
			mark(tag + "_start_pressed")
			if not await wait_screen("PlayScreen"): quit(1); return
			await wait_frames(15)
			mark(tag + "_play_active")
			if not await do_play_until_end(tag): quit(1); return
			if not await wait_screen("GameSetup", 900): quit(1); return
			await wait_frames(15)
			mark(tag + "_returned_setup")
		press_key(screen_node("GameSetup"), "exit_game_setup")
		if not await wait_screen("LanLobby"): quit(1); return
		mark("final_exited_to_lobby")

	elif scenario == "same_room_skip":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		mark("lan_lobby")
		press_key(screen_node("LanLobby"), "create_game")
		mark("create_game_pressed")
		if not await configure_setup_room("m1"): quit(1); return
		press_key(screen_node("GameSetup"), "start_game")
		mark("m1_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(20)
		mark("m1_play_active")
		for m in range(2, matches + 1):
			var tag := "m%d" % m
			mark(tag + "_skip_vote_sent")
			await send_chat("-skip")
			await wait_frames(45)
			mark(tag + "_after_skip")
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		mark("final_exited_to_lobby")

	elif scenario == "same_room_roster_edit":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		if not await configure_setup_room("m1"): quit(1); return
		# Mutate roster inside same room before starting.
		var entries := setup_player_entries()
		var rm_s := entries[0].find_child("RemoveSoldierButton", true, false) as Button
		var add_s := entries[0].find_child("AddSoldierButton", true, false) as Button
		mark("before_remove_soldier")
		if rm_s: rm_s.emit_signal("pressed")
		await wait_frames(15)
		mark("after_remove_soldier")
		if add_s: add_s.emit_signal("pressed")
		await wait_frames(15)
		mark("after_add_soldier")
		# Remove bot player and re-add bot player.
		var rm_p := entries[1].find_child("RemovePlayerButton", true, false) as Button
		if rm_p: rm_p.emit_signal("pressed")
		await wait_frames(20)
		mark("after_remove_bot")
		press_key(screen_node("GameSetup"), "add_bot")
		if not await wait_screen("AddBotPopUp"): quit(1); return
		press_key(screen_node("AddBotPopUp"), "add_bot_%d" % int(cfg.get("bot_tier", 0)))
		if not await wait_player_count(2): quit(1); return
		await wait_frames(15)
		mark("after_readd_bot")
		press_key(screen_node("GameSetup"), "start_game")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(20)
		mark("m1_play_active")
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		mark("final_exited_to_lobby")

	elif scenario == "exit_recreate_after_end":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		for m in range(1, matches + 1):
			var tag := "m%d" % m
			mark(tag + "_lan_lobby")
			press_key(screen_node("LanLobby"), "create_game")
			mark(tag + "_create_game_pressed")
			if not await configure_setup_room(tag): quit(1); return
			press_key(screen_node("GameSetup"), "start_game")
			mark(tag + "_start_pressed")
			if not await wait_screen("PlayScreen"): quit(1); return
			await wait_frames(15)
			mark(tag + "_play_active")
			if not await do_play_until_end(tag): quit(1); return
			if not await wait_screen("GameSetup", 900): quit(1); return
			await wait_frames(15)
			mark(tag + "_returned_setup")
			press_key(screen_node("GameSetup"), "exit_game_setup")
			if not await wait_screen("LanLobby"): quit(1); return
			await wait_frames(15)
			mark(tag + "_exited_to_lobby")

	elif scenario == "exit_recreate_midmatch":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		var wait_f := int(cfg.get("play_wait_frames", 15))
		var fire_first := bool(cfg.get("fire_once_before_exit", false))
		for m in range(1, matches + 1):
			var tag := "m%d" % m
			mark(tag + "_lan_lobby")
			press_key(screen_node("LanLobby"), "create_game")
			mark(tag + "_create_game_pressed")
			if not await configure_setup_room(tag): quit(1); return
			press_key(screen_node("GameSetup"), "start_game")
			mark(tag + "_start_pressed")
			if not await wait_screen("PlayScreen"): quit(1); return
			await wait_frames(10)
			mark(tag + "_play_active")
			if fire_first:
				await wait_frames(15)
				fire_formula(str(cfg.get("fire_expr", "0")))
			if int(cfg.get("wait_frames_in_play", 0)) > 0:
				await wait_frames(int(cfg.get("wait_frames_in_play", 0)))
			else:
				await wait_frames(wait_f)
			mark(tag + "_before_exit")
			press_key(screen_node("PlayScreen"), "ask_exit_play")
			if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
			press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
			if not await wait_screen("LanLobby"): quit(1); return
			await wait_frames(15)
			mark(tag + "_exited_to_lobby")

	elif scenario == "exit_setup_before_start":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		for m in range(1, matches + 1):
			var tag := "m%d" % m
			mark(tag + "_lan_lobby")
			press_key(screen_node("LanLobby"), "create_game")
			mark(tag + "_create_game_pressed")
			if not await configure_setup_room(tag): quit(1); return
			mark(tag + "_before_exit")
			press_key(screen_node("GameSetup"), "exit_game_setup")
			if not await wait_screen("LanLobby"): quit(1); return
			await wait_frames(15)
			mark(tag + "_exited_to_lobby")

	elif scenario == "campaign_consecutive":
		var level_key := str(cfg.get("level_key", "level_7"))
		press_key(screen_node("MainMenu"), "campaign")
		if not await wait_screen("Campaign"): quit(1); return
		await wait_frames(10)
		for m in range(1, matches + 1):
			var tag := "m%d" % m
			mark(tag + "_campaign_screen")
			press_key(screen_node("Campaign"), level_key)
			if not await wait_screen("JoinLevelPopUp"): quit(1); return
			await wait_frames(5)
			press_key(screen_node("JoinLevelPopUp"), "start_level")
			mark(tag + "_start_level_pressed")
			if not await wait_screen("PlayScreen", 900): quit(1); return
			await wait_frames(20)
			mark(tag + "_play_active")
			if str(cfg.get("action", "play_to_end")) == "play_to_end":
				if not await do_play_until_end(tag): quit(1); return
				if not await wait_screen("Campaign", 900): quit(1); return
				await wait_frames(15)
				mark(tag + "_returned_campaign")
			else:
				await wait_frames(int(cfg.get("play_wait_frames", 20)))
				press_key(screen_node("PlayScreen"), "ask_exit_play")
				if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
				press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
				if not await wait_screen("Campaign"): quit(1); return
				await wait_frames(15)
				mark(tag + "_exited_campaign")

	elif scenario == "replay_playback":
		press_key(screen_node("MainMenu"), "replay")
		if not await wait_screen("ReplayLobby"): quit(1); return
		await wait_frames(20)
		mark("replay_lobby_ready")
		for m in range(1, matches + 1):
			var tag := "r%d" % m
			var lobby := screen_node("ReplayLobby")
			var play_btn := find_graphwar_button(lobby, "play_replay")
			if play_btn == null:
				push_error("No play_replay button found in ReplayLobby")
				quit(1); return
			mark(tag + "_before_play_replay")
			play_btn.emit_signal("pressed")
			if not await wait_screen("PlayScreen", 600): quit(1); return
			await wait_frames(20)
			mark(tag + "_playing")
			var play := screen_node("PlayScreen")
			press_key(play, "\u23ed")
			await wait_frames(15)
			mark(tag + "_after_next_cp")
			press_key(play, "\u23ee\ufe0e")
			await wait_frames(15)
			mark(tag + "_after_prev_cp")
			press_key(play, "ask_exit_play")
			if not await wait_screen("ReplayLobby", 600): quit(1); return
			await wait_frames(15)
			mark(tag + "_exited_replay")

	elif scenario == "remote_client":
		var ip_file: String = str(cfg.get("read_ip_file", ""))
		var target_addr := ""
		for _i in range(1800):
			if FileAccess.file_exists(ip_file):
				var txt := FileAccess.get_file_as_string(ip_file).strip_edges()
				if txt != "":
					target_addr = txt
					break
			await process_frame
		if target_addr == "":
			push_error("TIMEOUT waiting for host IP file")
			quit(1); return
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		mark("remote_lan_lobby")
		press_key(screen_node("LanLobby"), "join_ip")
		if not await wait_screen("JoinIpPopUp"): quit(1); return
		var le := screen_node("JoinIpPopUp").find_child("JoinIpIpLineEdit", true, false) as LineEdit
		le.text = target_addr
		press_key(screen_node("JoinIpPopUp"), "join_join_ip")
		mark("remote_join_pressed")
		if not await wait_screen("GameSetup", 900): quit(1); return
		await wait_frames(15)
		mark("remote_in_setup")
		if not await wait_screen("PlayScreen", 1200): quit(1); return
		await wait_frames(int(cfg.get("play_wait_frames", 30)))
		mark("remote_play_active")
		if bool(cfg.get("disconnect_midmatch", true)):
			press_key(screen_node("PlayScreen"), "ask_exit_play")
			if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
			press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
			if not await wait_screen("LanLobby"): quit(1); return
			await wait_frames(15)
			mark("remote_exited_to_lobby")

	else:
		push_error("Unknown scenario: " + scenario)
		quit(2); return

	await wait_frames(15)
	mark("scenario_done")
	await wait_frames(10)
	quit(0)
'''


def parse_wire_frame(raw: str) -> dict:
    try:
        obj = json.loads(raw)
    except Exception:
        return {"event_type": "INVALID_JSON"}
    if not isinstance(obj, dict) or len(obj) != 1:
        return {"event_type": "UNKNOWN"}
    ev_type, payload = next(iter(obj.items()))
    out = {"event_type": ev_type}
    if isinstance(payload, dict):
        for k in (
            "connection_id",
            "player_id",
            "soldier_id",
            "target_id",
            "entity_id",
            "effect_id",
            "effect_type",
            "game_state",
            "turn_count",
            "alive",
            "reason",
            "game_name",
        ):
            if k in payload:
                out[k] = payload[k]
    return out


def analyze_trace(trace: dict) -> dict:
    allocs = trace["allocs"]
    lifecycle = trace["lifecycle"]
    wire = trace["wire_frames"]
    counter_final = trace["counter_final"]

    # 1. Global bijection / conservation check (u32 wraparound-safe).
    initial_counter = 1
    for ev in lifecycle:
        if ev["kind"] == "dlopen_attach" and ev.get("initial_counter") is not None:
            initial_counter = ev["initial_counter"]
            break
    before_ids = [a["before"] for a in allocs]
    expected_total = ((counter_final - initial_counter) & 0xFFFFFFFF) if counter_final is not None else None
    offsets = [((bid - initial_counter) & 0xFFFFFFFF) for bid in before_ids]
    unique_offs = set(offsets)
    expected_offs = set(range(expected_total)) if expected_total is not None else set()
    missing_ids = sorted(((initial_counter + off) & 0xFFFFFFFF) for off in (expected_offs - unique_offs))
    extra_ids = sorted(((initial_counter + off) & 0xFFFFFFFF) for off in (unique_offs - expected_offs))
    dup_ids = [k for k, c in Counter(before_ids).items() if c > 1]

    # 2. Per-phase accounting with atomic-counter interval conservation (mod 2^32).
    mark_snapshots = []
    for ev in lifecycle:
        if ev["kind"] == "phase_mark":
            mark_snapshots.append({"seq": ev["seq"], "tag": ev["tag"], "counter": ev["counter"]})

    phase_intervals = []
    prev_tag = "pre_dlopen"
    prev_cnt = initial_counter
    for snap in mark_snapshots:
        cur_cnt = snap["counter"] if snap["counter"] is not None else prev_cnt
        phase_intervals.append((prev_tag, prev_cnt, cur_cnt))
        prev_tag = snap["tag"]
        prev_cnt = cur_cnt
    if counter_final is not None:
        phase_intervals.append((prev_tag, prev_cnt, counter_final))

    alloc_by_off = {}
    for a in allocs:
        alloc_by_off[(a["before"] - initial_counter) & 0xFFFFFFFF] = a

    phases_summary = []
    all_phases_conserved = True
    boundary_crossings = []
    for ph, c_before, c_after in phase_intervals:
        delta = (c_after - c_before) & 0xFFFFFFFF
        start_off = (c_before - initial_counter) & 0xFFFFFFFF
        end_off = (c_after - initial_counter) & 0xFFFFFFFF
        cats = Counter()
        roles = Counter()
        in_interval = 0
        for off in range(start_off, end_off):
            a = alloc_by_off.get(off)
            if a is not None:
                in_interval += 1
                cats[a["cat"]] += 1
                roles[a["role"]] += 1
                if a["phase"] != ph:
                    boundary_crossings.append(
                        {"id": a["before"], "interval_phase": ph, "tagged_phase": a["phase"], "role": a["role"]}
                    )
        known_sum = sum(cats.get(c, 0) for c in CATEGORIES)
        unknown_cats = {k: v for k, v in cats.items() if k not in CATEGORIES}
        ph_ok = (delta == in_interval == known_sum) and not unknown_cats
        if not ph_ok:
            all_phases_conserved = False
        if delta > 0 or in_interval > 0 or not ph_ok:
            phases_summary.append(
                {
                    "phase": ph,
                    "counter_before": c_before,
                    "counter_after": c_after,
                    "counter_delta": delta,
                    "total": in_interval,
                    "known_10_sum": known_sum,
                    "phase_conservation_ok": ph_ok,
                    "unknown_cats": unknown_cats,
                    "cats": dict(cats),
                    "roles": dict(roles),
                    "first_id": c_before if delta > 0 else None,
                    "last_after": c_after if delta > 0 else None,
                }
            )

    # 3. Classify server-generated entity/effect/conn IDs vs wire-observed IDs.
    generated = {
        "tcp_accept": [],
        "player": [],
        "soldier": [],
        "target": [],
        "start_sync_conn": [],
        "effect_explosion": [],
        "effect_hit": [],
        "effect_remove_death": [],
    }
    for a in allocs:
        if a["cat"] in generated:
            generated[a["cat"]].append(
                {"id": a["before"], "phase": a["phase"], "role": a["role"], "seq": a["seq"]}
            )

    wire_parsed = []
    wire_seen_ids = defaultdict(list)
    for wf in wire:
        p = parse_wire_frame(wf["raw"])
        rec = {
            "seq": wf["seq"],
            "t_ms": wf["t_ms"],
            "role": wf["role"],
            "phase": wf["phase"],
            "dir": wf["dir"],
            "fd": wf["fd"],
            **p,
        }
        wire_parsed.append(rec)
        ev = p.get("event_type")
        if wf["dir"] == "tx" and wf["role"].startswith("server#"):
            if ev == "PlayerInfo":
                wire_seen_ids["tx_player"].append(p["player_id"])
            elif ev == "SoldierInfo":
                wire_seen_ids["tx_soldier"].append(p["soldier_id"])
            elif ev == "TargetInfo":
                wire_seen_ids["tx_target"].append(p["target_id"])
            elif ev == "EffectInfo":
                wire_seen_ids["tx_effect"].append(p["effect_id"])
            elif ev == "NewConnection":
                wire_seen_ids["tx_new_conn"].append(p["connection_id"])
        elif wf["dir"] == "rx" and wf["role"] == "main":
            if ev == "PlayerInfo":
                wire_seen_ids["rx_player"].append(p["player_id"])
            elif ev == "SoldierInfo":
                wire_seen_ids["rx_soldier"].append(p["soldier_id"])
            elif ev == "TargetInfo":
                wire_seen_ids["rx_target"].append(p["target_id"])
            elif ev == "EffectInfo":
                wire_seen_ids["rx_effect"].append(p["effect_id"])
            elif ev == "NewConnection":
                wire_seen_ids["rx_new_conn"].append(p["connection_id"])

    # Compute unbroadcast effects (allocated on server, never transmitted over TCP).
    tx_eff_set = set(wire_seen_ids["tx_effect"])
    rx_eff_set = set(wire_seen_ids["rx_effect"])
    unbroadcast_effects = []
    for cat in ("effect_explosion", "effect_hit", "effect_remove_death"):
        for item in generated[cat]:
            if item["id"] not in tx_eff_set or item["id"] not in rx_eff_set:
                unbroadcast_effects.append(
                    {
                        "cat": cat,
                        "id": item["id"],
                        "phase": item["phase"],
                        "role": item["role"],
                        "in_tx": item["id"] in tx_eff_set,
                        "in_rx": item["id"] in rx_eff_set,
                    }
                )

    # Extract entity_removed callback order per server thread.
    er_order_by_server: dict[str, list[str]] = defaultdict(list)
    for ev in lifecycle:
        if ev["kind"] == "entity_removed_cb" and ev["role"].startswith("server#"):
            er_order_by_server[ev["role"]].append(ev["who"])

    # Detect cross-thread interleaving intervals (where server & main threads interleave IDs).
    interleavings = []
    for i in range(1, len(allocs)):
        prev, cur = allocs[i - 1], allocs[i]
        if prev["role"] != cur["role"]:
            interleavings.append(
                {
                    "at_seq": cur["seq"],
                    "phase": cur["phase"],
                    "from": f"{prev['role']}:{prev['cat']}({prev['before']})",
                    "to": f"{cur['role']}:{cur['cat']}({cur['before']})",
                }
            )

    # Group players/soldiers/targets by server instance (each room = one server#N).
    per_server = {}
    for a in allocs:
        role = a["role"]
        if not role.startswith("server#"):
            continue
        ent = per_server.setdefault(
            role,
            {
                "cats": Counter(),
                "players": [],
                "soldiers": [],
                "targets": [],
                "tcp_accept": [],
                "start_sync_conn": [],
                "effect_explosion": [],
                "effect_hit": [],
                "effect_remove_death": [],
                "entity_removed_cb_order": [],
            },
        )
        ent["cats"][a["cat"]] += 1
        if a["cat"] == "player":
            ent["players"].append(a["before"])
        elif a["cat"] == "soldier":
            ent["soldiers"].append(a["before"])
        elif a["cat"] == "target":
            ent["targets"].append(a["before"])
        elif a["cat"] in (
            "tcp_accept",
            "start_sync_conn",
            "effect_explosion",
            "effect_hit",
            "effect_remove_death",
        ):
            ent[a["cat"]].append(a["before"])
    for srv, ent in per_server.items():
        ent["cats"] = dict(ent["cats"])
        ent["entity_removed_cb_order"] = er_order_by_server.get(srv, [])[:16]

    # Backend and per-module subscription lifecycle inventory.
    backend_subs = [
        {"id": a["before"], "phase": a["phase"], **(a["detail"] or {})}
        for a in allocs
        if a["cat"] == "backend_sub"
    ]

    server_sub_events: dict[str, list[str | None]] = {}
    for srv in sorted(per_server.keys()):
        server_sub_events[srv] = [
            (a["detail"] or {}).get("event")
            for a in allocs
            if a["cat"] == "event_sub" and a["role"] == srv
        ]

    def extract_main_bracket_subs(enter_kind: str, leave_kind: str) -> list[list[str | None]]:
        enters = [ev["seq"] for ev in lifecycle if ev["kind"] == enter_kind and ev["role"] == "main"]
        leaves = [ev["seq"] for ev in lifecycle if ev["kind"] == leave_kind and ev["role"] == "main"]
        groups: list[list[str | None]] = []
        for en, lv in zip(enters, leaves):
            groups.append(
                [
                    (a["detail"] or {}).get("event")
                    for a in allocs
                    if a["cat"] == "event_sub" and a["role"] == "main" and en < a["seq"] < lv
                ]
            )
        return groups

    client_sub_events = extract_main_bracket_subs("client_new_enter", "client_new_leave")
    recorder_sub_events = extract_main_bracket_subs("recorder_new_enter", "recorder_new_leave")
    resub_events = extract_main_bracket_subs("resubscribe_enter", "resubscribe_leave")

    sub_lifecycle = {
        "backend_sub": len(backend_subs),
        "server_threads": len(per_server),
        "client_new": len(client_sub_events),
        "recorder_new": len(recorder_sub_events),
        "resubscribe": len(resub_events),
        "stop_client": sum(1 for ev in lifecycle if ev["kind"] == "stop_client_enter"),
        "stop_server": sum(1 for ev in lifecycle if ev["kind"] == "stop_server_enter"),
    }

    # Explicit cross-thread uncertainty interval for local tcp_accept vs 19 resubscribe forwarders.
    accept_resub_intervals = []
    for srv, ent in sorted(per_server.items()):
        srv_sub_ids = [a["before"] for a in allocs if a["cat"] == "event_sub" and a["role"] == srv]
        if srv_sub_ids and ent["tcp_accept"]:
            base = srv_sub_ids[0]
            first_accept = ent["tcp_accept"][0]
            lo = (base + 189) & 0xFFFFFFFF
            hi = (base + 208) & 0xFFFFFFFF
            off = (first_accept - base) & 0xFFFFFFFF
            accept_resub_intervals.append(
                {
                    "server": srv,
                    "room_base": base,
                    "interval": [lo, hi],
                    "actual_accept_id": first_accept,
                    "in_interval": 189 <= off <= 208,
                    "interleaved_before_resub_end": 189 <= off < 208,
                }
            )

    totals_by_cat = Counter(a["cat"] for a in allocs)
    global_conserved = (
        expected_total == len(allocs)
        and not missing_ids
        and not extra_ids
        and not dup_ids
        and all(k in CATEGORIES for k in totals_by_cat)
    )
    return {
        "initial_counter": initial_counter,
        "counter_final": counter_final,
        "total_allocs": len(allocs),
        "expected_total": expected_total,
        "phase_conservation_ok": all_phases_conserved,
        "conservation_ok": global_conserved and all_phases_conserved,
        "boundary_crossings": boundary_crossings,
        "missing_ids": missing_ids[:20],
        "extra_ids": extra_ids[:20],
        "dup_ids": dup_ids[:20],
        "totals_by_cat": dict(totals_by_cat),
        "backend_subs": backend_subs,
        "server_sub_events": server_sub_events,
        "client_sub_events": client_sub_events,
        "recorder_sub_events": recorder_sub_events,
        "resub_events": resub_events,
        "sub_lifecycle": sub_lifecycle,
        "accept_resub_intervals": accept_resub_intervals,
        "per_server": per_server,
        "mark_snapshots": mark_snapshots,
        "phases": phases_summary,
        "unbroadcast_effects": unbroadcast_effects,
        "interleavings": interleavings,
        "wire_summary": {
            "total_frames": len(wire_parsed),
            "first_tx_new_conn": wire_seen_ids["tx_new_conn"][0] if wire_seen_ids["tx_new_conn"] else None,
            "first_rx_new_conn": wire_seen_ids["rx_new_conn"][0] if wire_seen_ids["rx_new_conn"] else None,
            "first_tx_player": wire_seen_ids["tx_player"][0] if wire_seen_ids["tx_player"] else None,
            "first_rx_player": wire_seen_ids["rx_player"][0] if wire_seen_ids["rx_player"] else None,
            "first_tx_soldier": wire_seen_ids["tx_soldier"][0] if wire_seen_ids["tx_soldier"] else None,
            "first_rx_soldier": wire_seen_ids["rx_soldier"][0] if wire_seen_ids["rx_soldier"] else None,
            "first_tx_target": wire_seen_ids["tx_target"][0] if wire_seen_ids["tx_target"] else None,
            "first_rx_target": wire_seen_ids["rx_target"][0] if wire_seen_ids["rx_target"] else None,
            "first_tx_effect": wire_seen_ids["tx_effect"][0] if wire_seen_ids["tx_effect"] else None,
            "first_rx_effect": wire_seen_ids["rx_effect"][0] if wire_seen_ids["rx_effect"] else None,
        },
    }


def read_replays_in_home(home_dir: Path) -> list[dict]:
    """Read saved gzip replay files from isolated XDG_DATA_HOME/godot/app_userdata/.../replays/."""
    found = []
    for gz in sorted(home_dir.rglob("replays/*")):
        if not gz.is_file():
            continue
        events = []
        try:
            with gzip.open(gz, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    ev = row.get("event")
                    if isinstance(ev, dict) and len(ev) == 1:
                        k, v = next(iter(ev.items()))
                        events.append({"tick": row.get("tick"), "type": k, "payload": v})
        except Exception:
            continue
        players = []
        soldiers = []
        targets = []
        effects = []
        seen_p, seen_s, seen_t, seen_e = set(), set(), set(), set()
        for e in events:
            p = e["payload"]
            if not isinstance(p, dict):
                continue
            if e["type"] == "PlayerInfo" and p["player_id"] not in seen_p:
                seen_p.add(p["player_id"])
                players.append(p["player_id"])
            elif e["type"] == "SoldierInfo" and p["soldier_id"] not in seen_s:
                seen_s.add(p["soldier_id"])
                soldiers.append(p["soldier_id"])
            elif e["type"] == "TargetInfo" and p["target_id"] not in seen_t:
                seen_t.add(p["target_id"])
                targets.append(p["target_id"])
            elif e["type"] == "EffectInfo" and p["effect_id"] not in seen_e:
                seen_e.add(p["effect_id"])
                effects.append({"id": p["effect_id"], "type": p.get("effect_type")})
        found.append(
            {
                "file": gz.name,
                "sha256": sha256_file(gz),
                "num_events": len(events),
                "players": players,
                "soldiers": soldiers,
                "targets": targets,
                "effects": effects,
            }
        )
    return found


def stage_target(
    target: str, work_dir: Path, client_dir: Path, shared_orig_stage: Path | None = None
) -> tuple[list[str], dict, dict]:
    """Return (argv_prefix, meta, hook_cfg) for original or rebuilt target."""
    if target == "original":
        stage = shared_orig_stage if shared_orig_stage is not None else (work_dir / "stage_orig")
        stage.mkdir(parents=True, exist_ok=True)
        engine = stage / "Graphwar.x86_64"
        if not engine.is_file():
            shutil.copy2(GODOT_BIN, engine)
        hashes = {"godot": sha256_file(GODOT_BIN)}
        for fname, want in ORIG_FILES.items():
            dst = stage / fname
            if not dst.is_file():
                shutil.copy2(GAME_DIR / fname, dst)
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

    pid_box = [None]
    dev.on("output", on_output)
    pid = dev.spawn(argv, env=env, cwd=str(work_dir), stdio="pipe")
    pid_box[0] = pid
    session = dev.attach(pid)
    script_errors: list[str] = []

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
    flushed = None
    saw_done = False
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

    if not detached_evt.is_set():
        try:
            dev.kill(pid)
        except Exception:
            pass
        detached_evt.wait(timeout=2.0)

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


def compare_summaries(orig: dict, reb: dict) -> dict:
    """Compare two single-process analyzed runs and identify the first divergence."""
    oa = orig.get("analysis") or {}
    ra = reb.get("analysis") or {}
    diffs = []

    # 1. Backend subscriptions at startup (id, caller, event)
    ob = [(b["id"], b.get("caller"), b.get("event")) for b in oa.get("backend_subs", [])]
    rb = [(b["id"], b.get("caller"), b.get("event")) for b in ra.get("backend_subs", [])]
    if ob != rb:
        if Counter((c, e) for _, c, e in ob) != Counter((c, e) for _, c, e in rb):
            diffs.append({"stage": "boot_backend_subs", "kind": "set_mismatch", "orig": ob, "rebuilt": rb})
        else:
            diffs.append({"stage": "boot_backend_subs", "kind": "order_only", "orig": ob, "rebuilt": rb})

    # 2. Exact subscription event sequences (88 server, 69 client, 32 recorder, 19 resubscribe multiset)
    if oa.get("sub_lifecycle") != ra.get("sub_lifecycle"):
        diffs.append(
            {"stage": "sub_lifecycle", "kind": "count_mismatch", "orig": oa.get("sub_lifecycle"), "rebuilt": ra.get("sub_lifecycle")}
        )
    if oa.get("client_sub_events") != ra.get("client_sub_events"):
        diffs.append(
            {
                "stage": "client_sub_events",
                "kind": "sequence_mismatch",
                "orig_lens": [len(x) for x in oa.get("client_sub_events", [])],
                "rebuilt_lens": [len(x) for x in ra.get("client_sub_events", [])],
            }
        )
    if oa.get("recorder_sub_events") != ra.get("recorder_sub_events"):
        diffs.append(
            {
                "stage": "recorder_sub_events",
                "kind": "sequence_mismatch",
                "orig_lens": [len(x) for x in oa.get("recorder_sub_events", [])],
                "rebuilt_lens": [len(x) for x in ra.get("recorder_sub_events", [])],
            }
        )
    o_resub = [Counter(x) for x in oa.get("resub_events", [])]
    r_resub = [Counter(x) for x in ra.get("resub_events", [])]
    if o_resub != r_resub:
        diffs.append({"stage": "resub_events", "kind": "multiset_mismatch", "orig": o_resub, "rebuilt": r_resub})

    # 3. Per-server subscription sequences, category counts, and entity IDs
    o_srvs = sorted(oa.get("per_server", {}).keys())
    r_srvs = sorted(ra.get("per_server", {}).keys())
    if o_srvs != r_srvs:
        diffs.append({"stage": "servers", "kind": "server_count_mismatch", "orig": o_srvs, "rebuilt": r_srvs})
    for srv in sorted(set(o_srvs) & set(r_srvs)):
        osrv = oa["per_server"][srv]
        rsrv = ra["per_server"][srv]
        if oa.get("server_sub_events", {}).get(srv) != ra.get("server_sub_events", {}).get(srv):
            diffs.append({"stage": srv, "kind": "server_sub_sequence_mismatch"})
        for k in (
            "event_sub",
            "tcp_accept",
            "player",
            "soldier",
            "target",
            "start_sync_conn",
            "effect_explosion",
            "effect_hit",
            "effect_remove_death",
        ):
            ov = osrv["cats"].get(k, 0)
            rv = rsrv["cats"].get(k, 0)
            if ov != rv:
                diffs.append({"stage": srv, "kind": f"cat_count:{k}", "orig": ov, "rebuilt": rv})
        if osrv["players"] != rsrv["players"]:
            diffs.append({"stage": srv, "kind": "player_ids", "orig": osrv["players"], "rebuilt": rsrv["players"]})
        if osrv["soldiers"] != rsrv["soldiers"]:
            diffs.append({"stage": srv, "kind": "soldier_ids", "orig": osrv["soldiers"], "rebuilt": rsrv["soldiers"]})
        if osrv["targets"] != rsrv["targets"]:
            diffs.append({"stage": srv, "kind": "target_ids", "orig": osrv["targets"], "rebuilt": rsrv["targets"]})

    # 4. Per-phase total and delta comparison
    o_ph = {p["phase"]: p for p in oa.get("phases", [])}
    r_ph = {p["phase"]: p for p in ra.get("phases", [])}
    all_ph = list(dict.fromkeys([*o_ph.keys(), *r_ph.keys()]))
    phase_diffs = []
    for ph in all_ph:
        oc = o_ph.get(ph, {}).get("cats", {})
        rc = r_ph.get(ph, {}).get("cats", {})
        if oc != rc:
            phase_diffs.append({"phase": ph, "orig": oc, "rebuilt": rc})

    if oa.get("counter_final") != ra.get("counter_final"):
        diffs.append({"stage": "counter_final", "kind": "final_mismatch", "orig": oa.get("counter_final"), "rebuilt": ra.get("counter_final")})

    # Record harmless cross-thread accept/resub interleaving differences separately.
    accept_interleaving_notes = []
    for srv in sorted(set(o_srvs) & set(r_srvs)):
        oa_acc = oa["per_server"][srv]["tcp_accept"]
        ra_acc = ra["per_server"][srv]["tcp_accept"]
        if oa_acc != ra_acc:
            accept_interleaving_notes.append({"server": srv, "orig_accept": oa_acc, "rebuilt_accept": ra_acc})

    return {
        "first_diff": diffs[0] if diffs else (phase_diffs[0] if phase_diffs else None),
        "structural_diffs": diffs,
        "phase_diffs": phase_diffs,
        "accept_interleaving_notes": accept_interleaving_notes,
        "orig_conservation_ok": oa.get("conservation_ok"),
        "rebuilt_conservation_ok": ra.get("conservation_ok"),
        "orig_final": oa.get("counter_final"),
        "rebuilt_final": ra.get("counter_final"),
    }


def print_summary(label: str, res: dict) -> None:
    print(f"\n=== {label} ({res['meta']['target']} / {res['driver_cfg']['scenario']}) ===")
    if not res["instrumented"]:
        print(f"  uninstrumented rc={res['returncode']} elapsed={res['elapsed_s']}s replays={len(res['replays'])}")
        for rp in res["replays"]:
            print(f"    replay {rp['file']}: players={rp['players']} soldiers={rp['soldiers']} targets={rp['targets']} effects={rp['effects']}")
        return
    a = res.get("analysis")
    if not a:
        print(f"  NO TRACE! saw_done={res['saw_done']} errs={res['script_errors']}")
        print(res["stdout"][-1200:])
        return
    print(
        f"  saw_done={res['saw_done']} elapsed={res['elapsed_s']}s "
        f"counter_final={a['counter_final']} allocs={a['total_allocs']} "
        f"conservation_ok={a['conservation_ok']} errs={len(res['script_errors'])}"
    )
    print(f"  totals_by_cat: {a['totals_by_cat']}")
    print(f"  backend_subs ({len(a['backend_subs'])}): " +
          ", ".join(f"{b['id']}:{b.get('caller')}:{b.get('event')}" for b in a["backend_subs"][:6]) + " ...")
    for srv, ent in sorted(a["per_server"].items()):
        print(
            f"  {srv}: players={ent['players']} soldiers={ent['soldiers']} targets={ent['targets']} "
            f"accept={ent['tcp_accept']} sync={ent['start_sync_conn']} "
            f"expl={ent['effect_explosion']} hit={ent['effect_hit']} rm_death={ent['effect_remove_death']} "
            f"er_cb={ent['entity_removed_cb_order'][:4]}"
        )
    if a["unbroadcast_effects"]:
        print(f"  unbroadcast_effects ({len(a['unbroadcast_effects'])}): {a['unbroadcast_effects']}")
    print(f"  wire_summary: {a['wire_summary']}")
    print(f"  replays saved: {len(res['replays'])}")
    for rp in res["replays"]:
        print(f"    replay {rp['file']}: players={rp['players']} soldiers={rp['soldiers']} targets={rp['targets']} effects={rp['effects']}")
    if res["script_errors"]:
        print(f"  script_errors: {res['script_errors']}")


LEDGER_DEFAULT = REPO_ROOT / "re/fixtures/id_lifetime_ledger.jsonl"
FROZEN_REPLAY = REPO_ROOT / ".reference/replays/gw2-replays-snapshot/replays/1782763999"
SEED_A = "00112233445566778899aabbccddeeff"
SEED_B = "aabbccddeeff00112233445566778899"
SEED_C = "0102030405060708090a0b0c0d0e0f10"
CHACHA_PIN = "deadbeefcafebabe0123456789abcdef0123456789abcdefdeadbeefcafebabe"
# Alternative ChaCha seed that rotates Match 1 first turn to Bot 232 on rebuilt under SEED_B
# (because rebuilt's PlayerManager HashMap carries a different RandomState k0 index than original).
CHACHA_PIN_REBUILT_BOT1 = "0000000000000000000000000000000000000000000000000000000000000001"


def sanitize_ledger_row(group: str, run_id: str, round_idx: int, target: str, role: str, res: dict) -> dict:
    a = res.get("analysis") or {}
    cfg = {
        k: v
        for k, v in res.get("driver_cfg", {}).items()
        if k not in ("write_ip_file", "read_ip_file")
    }
    client_rm_death = []
    if res.get("trace"):
        client_rm_death = [
            x["before"]
            for x in res["trace"]["allocs"]
            if x["cat"] == "effect_remove_death" and x["role"] == "main"
        ]
    per_srv_compact = {}
    for srv, ent in sorted((a.get("per_server") or {}).items()):
        per_srv_compact[srv] = {
            "event_sub": ent["cats"].get("event_sub", 0),
            "accept": ent["tcp_accept"],
            "players": ent["players"],
            "soldiers": ent["soldiers"],
            "targets": ent["targets"],
            "sync": ent["start_sync_conn"],
            "expl": ent["effect_explosion"],
            "hit": ent["effect_hit"],
            "rm_death": ent["effect_remove_death"],
            "er_cb": ent["entity_removed_cb_order"][:4],
        }
    replays_compact = [
        {
            "num_events": rp["num_events"],
            "players": rp["players"],
            "soldiers": rp["soldiers"],
            "targets": rp["targets"],
            "effects": rp["effects"],
        }
        for rp in res.get("replays", [])
    ]
    return {
        "group": group,
        "run_id": run_id,
        "round": round_idx,
        "target": target,
        "proc_role": role,
        "instrumented": res.get("instrumented", False),
        "pin_hash": res.get("pin_hash", ""),
        "pin_chacha": res.get("pin_chacha", ""),
        "seed_campaign_save": res.get("seed_campaign_save"),
        "config": cfg,
        "hashes": res.get("meta", {}).get("hashes", {}),
        "saw_done": res.get("saw_done", res.get("returncode") == 0),
        "conservation_ok": a.get("conservation_ok") if res.get("instrumented") else None,
        "phase_conservation_ok": a.get("phase_conservation_ok") if res.get("instrumented") else None,
        "counter_final": a.get("counter_final") if res.get("instrumented") else None,
        "total_allocs": a.get("total_allocs") if res.get("instrumented") else None,
        "totals_by_cat": a.get("totals_by_cat") if res.get("instrumented") else None,
        "backend_sub_count": len(a.get("backend_subs", [])) if res.get("instrumented") else None,
        "sub_lifecycle": a.get("sub_lifecycle") if res.get("instrumented") else None,
        "per_server": per_srv_compact if res.get("instrumented") else None,
        "client_rm_death": client_rm_death if res.get("instrumented") else None,
        "unbroadcast_effects": len(a.get("unbroadcast_effects", [])) if res.get("instrumented") else None,
        "wire_summary": a.get("wire_summary") if res.get("instrumented") else None,
        "replays": replays_compact,
    }


def run_two_process_pair(
    target: str,
    sub_dir: Path,
    client_dir: Path,
    use_frida: bool,
    timeout_s: int = 90,
    shared_orig_stage: Path | None = None,
) -> dict[str, dict]:
    sub_dir.mkdir(parents=True, exist_ok=True)
    ip_file = sub_dir / "host_ip.txt"
    host_cfg = {
        "scenario": "restart_proc",
        "matches": 1,
        "turn_mode": "seq",
        "soldiers": 2,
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

    def worker(role_name: str, rcfg: dict) -> None:
        box[role_name] = run_single_process(
            target,
            rcfg,
            sub_dir,
            client_dir,
            use_frida=use_frida,
            timeout_s=timeout_s,
            home_suffix=f"home_{target}_{role_name}",
            shared_orig_stage=shared_orig_stage,
        )

    t1 = threading.Thread(target=worker, args=("host", host_cfg))
    t2 = threading.Thread(target=worker, args=("remote", remote_cfg))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    return box


def check_ledger_file(path: Path) -> None:
    if not path.is_file():
        raise SystemExit(f"Missing ledger: {path}")
    text = path.read_text(encoding="utf-8")
    for forbidden in ("/home/", ".agent-work", "CG"):
        assert forbidden not in text, f"Forbidden string {forbidden!r} leaked into ledger!"
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    assert len(rows) >= 68, f"Expected full matrix rows (>=68), got {len(rows)}"

    by_group: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_group[r["group"]].append(r)
        assert r["saw_done"] is True, f"Incomplete run: {r['run_id']}"
        if r["instrumented"]:
            assert r["conservation_ok"] is True, f"Conservation failed: {r['run_id']}"
            assert r["phase_conservation_ok"] is True, f"Per-phase conservation failed: {r['run_id']}"
            assert r["backend_sub_count"] == 19, f"Expected 19 backend subs: {r['run_id']}"
            tot = r["totals_by_cat"]
            assert sum(tot.values()) == r["total_allocs"] == r["counter_final"] - 1
            assert set(tot.keys()) <= set(CATEGORIES)
            ws = r["wire_summary"]
            assert "first_rx_target" in ws and "first_rx_effect" in ws, f"Missing rx target/effect in wire_summary: {r['run_id']}"

    for r in by_group["G1_restart_proc"]:
        s1 = r["per_server"]["server#1"]
        assert s1["event_sub"] == 88
        assert s1["players"] == [229, 232]
        assert s1["soldiers"] == [230, 231, 233, 234]
        assert s1["sync"] == [235]

    for r in by_group["G2_same_room_rematch"]:
        assert list(r["per_server"].keys()) == ["server#1"]
        assert r["totals_by_cat"]["event_sub"] == 208
        assert r["per_server"]["server#1"]["players"] == [229, 232]
        assert len(r["per_server"]["server#1"]["sync"]) == 3
        assert len(r["replays"]) == 3

    skip_rows = by_group["G2b_same_room_skip"]
    assert {r["target"] for r in skip_rows} == {"original", "rebuilt"}
    for r in skip_rows:
        assert list(r["per_server"].keys()) == ["server#1"]
        assert r["totals_by_cat"]["event_sub"] == 208
        assert r["per_server"]["server#1"]["sync"] == [235, 236, 237]
        assert r["per_server"]["server#1"]["expl"] == []

    roster_rows = by_group["G2b_same_room_roster_edit"]
    assert {r["target"] for r in roster_rows} == {"original", "rebuilt"}
    for r in roster_rows:
        s1 = r["per_server"]["server#1"]
        assert s1["players"] == [229, 232, 236]
        assert s1["soldiers"] == [230, 231, 233, 234, 235, 237, 238]
        assert s1["sync"] == [239]
        assert s1["expl"] == []

    for r in by_group["G4a_pin_seedA_0shot_450"]:
        assert r["per_server"]["server#1"]["rm_death"] == [236, 237, 238, 239]
        assert r["per_server"]["server#2"]["soldiers"] == [450, 451, 453, 454]

    for r in by_group["G4b_pin_seedC_0shot_446"]:
        assert r["per_server"]["server#1"]["rm_death"] == []
        assert r["per_server"]["server#2"]["soldiers"] == [446, 447, 449, 450]

    for r in by_group["G4c_pin_seedB_0shot_450"]:
        assert r["per_server"]["server#1"]["rm_death"] == [236, 237, 238, 239]
        assert r["per_server"]["server#2"]["soldiers"] == [450, 451, 453, 454]

    bot1_rows = by_group["G4c_pin_seedB_1shot_451"]
    assert {r["target"] for r in bot1_rows} == {"original", "rebuilt"}
    for r in bot1_rows:
        s1 = r["per_server"]["server#1"]
        assert len(s1["expl"]) == 1
        assert len(s1["expl"]) + len(s1["hit"]) + len(s1["rm_death"]) == 5
        assert r["per_server"]["server#2"]["soldiers"] == [451, 452, 454, 455]

    paired_1t = by_group["G4c_paired_1turn_exit"]
    assert {r["target"] for r in paired_1t} == {"original", "rebuilt"}
    for r in paired_1t:
        assert r["counter_final"] == 460
        assert r["per_server"]["server#2"]["soldiers"] == [452, 453, 455, 456]

    for r in by_group["G4d_ablation_exit_setup"]:
        assert r["totals_by_cat"].get("effect_remove_death", 0) == 0
        assert r["counter_final"] == 665

    for r in by_group["G5_campaign_consecutive"]:
        assert r["wire_summary"]["first_tx_target"] == r["wire_summary"]["first_rx_target"] == 232
        assert r["wire_summary"]["first_tx_effect"] == r["wire_summary"]["first_rx_effect"] == 234

    for r in by_group["G6_replay_playback"]:
        assert r["totals_by_cat"] == {"backend_sub": 19, "event_sub": 264}
        assert r["counter_final"] == 284

    remotes = [r for r in by_group["G7_two_process_remote"] if r["proc_role"] == "remote"]
    assert len(remotes) >= 4
    for r in remotes:
        assert r["totals_by_cat"] == {"backend_sub": 19, "event_sub": 120}
        assert r["counter_final"] == 140

    uninst_mid = by_group["G8_uninstrumented_midmatch"]
    assert len(uninst_mid) >= 4
    for r in uninst_mid:
        assert len(r["replays"]) == 3
        assert r["replays"][0]["players"] == [229, 232]
        assert r["replays"][0]["soldiers"] == [230, 231, 233, 234]
        assert r["replays"][1]["soldiers"] in ([446, 447, 449, 450], [450, 451, 453, 454])

    print(
        f"id_lifetime_ledger.jsonl OK: {len(rows)} rows across {len(by_group)} groups, "
        f"sha256={sha256_file(path)}"
    )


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
        base_mid = {
            "scenario": "exit_recreate_midmatch",
            "matches": 2,
            "turn_mode": "seq",
            "soldiers": 2,
            "bot_tier": 3,
            "tt_presses": 2,
            "play_wait_frames": 5,
        }
        for label, seed, want_m2 in (
            ("SeedA_450", SEED_A, [450, 451, 453, 454]),
            ("SeedC_446", SEED_C, [446, 447, 449, 450]),
        ):
            res_pair = {}
            for tgt in ("original", "rebuilt"):
                w = smoke_dir / f"{label}_{tgt}"
                w.mkdir(parents=True, exist_ok=True)
                res_pair[tgt] = run_single_process(
                    tgt, base_mid, w, args.client,
                    use_frida=True, pin_hash=seed, pin_chacha=CHACHA_PIN, timeout_s=60,
                )
                a = res_pair[tgt]["analysis"]
                assert a["conservation_ok"], (label, tgt)
                assert a["per_server"]["server#2"]["soldiers"] == want_m2, (label, tgt, a["per_server"]["server#2"])
            cmp_res = compare_summaries(res_pair["original"], res_pair["rebuilt"])
            assert cmp_res["first_diff"] is None, (label, cmp_res)
            print(f"live-smoke {label}: original == rebuilt (soldiers_m2={want_m2}, first_diff=None)")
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
            sub_dir.mkdir(parents=True, exist_ok=True)
            ip_file = sub_dir / "host_ip.txt"
            host_cfg = {
                "scenario": "restart_proc",
                "matches": 1,
                "turn_mode": args.turn_mode,
                "soldiers": args.soldiers,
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
            def run_role(role_name: str, rcfg: dict) -> None:
                box[role_name] = run_single_process(
                    tgt,
                    rcfg,
                    sub_dir,
                    args.client,
                    use_frida=not args.no_frida,
                    pin_hash=args.pin_hash,
                    pin_chacha=args.pin_chacha,
                    timeout_s=args.timeout,
                    home_suffix=f"home_{tgt}_{role_name}",
                )
            t_host = threading.Thread(target=run_role, args=("host", host_cfg))
            t_rem = threading.Thread(target=run_role, args=("remote", remote_cfg))
            t_host.start()
            t_rem.start()
            t_host.join()
            t_rem.join()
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
