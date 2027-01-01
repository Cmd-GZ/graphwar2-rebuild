"""Frida instrumentation agent and headless Godot traced runner for HashMap order comparison."""
from __future__ import annotations

import json
from pathlib import Path
import re
import signal
import tempfile
import threading
import time

import frida

from godot_expected import ANSI, FATAL
from id_lifetime_analysis import require
from id_lifetime_cases import CHACHA_PIN, HOST, REMOTE, SEED_A
from id_lifetime_probe import ensure_loopback_only, make_isolated_env, stage_target

from hashmap_order_analysis import annotate_and_verify, release_site_ordinals
from hashmap_order_p1 import SKIP_MARKS, check_room_capture
from hashmap_order_scenarios import CUSTOM_DRIVER, scenarios_list
from hashmap_order_static import (
    ORIG_FORCE_UPDATE_CB_FN,
    ORIG_RESUB_FN,
    ORIG_SHARED_CALLER_FNS,
    ORIG_SO,
    extract_orig_k0_sites,
    extract_rebuilt_release_k0_sites,
    resolve_rebuilt_backend_subs,
    resolve_rebuilt_force_update_cb,
    resolve_rebuilt_release_hooks,
    resolve_rebuilt_rs_sites,
)


def _p1_entries(target, orig_fdes, rebuilt_syms):
    entries = {}
    for kind, rva, symbol in (
        ("parse", 0x4ED670, "<gw2_rebuild::math_function::MathFunction>::new"),
        ("shot", 0x3C2BC0, "<gw2_rebuild::graphwar_shot_calculator::GraphwarShotCalculator>::calculate_shot_results"),
    ):
        if target == "original":
            matches = {a for a, _ in orig_fdes if a == rva}
        else:
            matches = {a for a, _, name in rebuilt_syms if name == symbol}
        require(len(matches) == 1, f"{target}: expected one {kind} entry for --p1-tail")
        entries[kind] = matches.pop()
    return entries


# Separate from the stacks used to assign canonical tags. The return RVA
# belongs to the enclosing parser/shot entry, not to a RandomState call.
_P1_HOOKS = """
  const scope = {}, calls = {};
  for (const [kind, entry] of Object.entries(CFG.p1_entries)) {
    Interceptor.attach(modBase.add(entry), {
      onEnter() {
        const tid = Process.getCurrentThreadId();
        if (!roleOf(tid).startsWith('server#')) return;
        this.owner = tid;
        this.previous = scope[tid];
        const ret = this.returnAddress;
        const rva = ret.compare(modBase) >= 0 && ret.compare(modEnd) < 0
          ? ret.sub(modBase).toUInt32() : 0;
        calls[tid] = (calls[tid] || 0) + 1;
        scope[tid] = { kind, entry, rva, call: calls[tid] };
        pushLife('p1_enter', { scope: scope[tid] });
      },
      onLeave() {
        if (this.owner === undefined) return;
        pushLife('p1_leave', { scope: scope[this.owner] });
        scope[this.owner] = this.previous;
      },
    });
  }
"""


def build_agent_js(cfg: dict) -> str:
    draw_hooks = ""
    if "drawers" in cfg:
        from rematch_polygons import DRAW_TRACE
        draw_hooks = DRAW_TRACE
    p1_scope = "scope: scope[tid] || null, " if cfg.get("p1_entries") else ""
    setup = attach = window = ""
    if cfg.get("echo_sites"):
        from hashmap_echo_stack import SCOPE
        setup = SCOPE
        attach = "echoSites();"
        window = "echoWindow(roleOf(tid), dir, txt);"
        p1_scope += "echo_path: echoStack.length && roleOf(tid) === 'main' ? echoStack.slice() : undefined, "
    return f"""
'use strict';
const CFG = {json.dumps(cfg)};
const IS_ORIG = CFG.target === 'original';
const PIN_HASH = CFG.pin_hash || '';
const PIN_CHACHA = CFG.pin_chacha || '';
const ORIG_K0_SITES = CFG.orig_k0_sites || [];
const ORIG_SHARED = CFG.orig_shared_callers || [];
const REBUILT_RS_ADDRS = CFG.rebuilt_rs_addrs || [];
const REBUILT_K0_SITES = CFG.rebuilt_k0_sites || [];
const REBUILT_SHARED = CFG.rebuilt_shared_callers || [];
const REBUILT_CTOR_HOOKS = CFG.rebuilt_ctor_hooks || [];

let modBase = null;
let modEnd = null;
let attached = false;
let seq = 0;
let currentPhase = 'pre_dlopen';

let serverSeq = 0;
let searchSeq = 0;
const tidRole = {{}};

function roleOf(tid) {{
  return tidRole[tid] || ('tid:' + tid);
}}

const mapInits = [];
const lifecycle = [];
const entropyLog = [];
const wireFrames = [];
const txBufs = {{}};
const rxBufs = {{}};
const sharedCallerStack = {{}};
const pendingEventSub = {{}};
const pendingBackendSub = {{}};
const pendingCtorStack = {{}};
const inResubscribe = {{}};
const inPollingRx = {{}};

function pushLife(kind, extra) {{
  const tid = Process.getCurrentThreadId();
  const row = {{ seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase, kind: kind }};
  if (extra) for (const k of Object.keys(extra)) row[k] = extra[k];
  lifecycle.push(row);
}}

function safeUtf8(ptr, len) {{
  if (ptr.isNull() || len <= 0 || len > 128) return '';
  try {{ return ptr.readUtf8String(len); }} catch (e) {{ return ''; }}
}}

const KNOWN_MODS = new Set([
  'libgw2_rebuild.so', 'libgraphwarrust.so', 'Graphwar.x86_64',
  'Godot_v4.7.2-stable_linux.x86_64', 'libc.so.6', 'libm.so.6',
  'libgcc_s.so.1', 'libstdc++.so.6', 'ld-linux-x86-64.so.2',
]);
function redactAddr(addr) {{
  if (!addr || addr.isNull()) return 'null';
  try {{
    const m = Process.findModuleByAddress(addr);
    if (!m) {{
      const r = Process.findRangeByAddress(addr);
      return r ? ('anonymous+' + addr.sub(r.base).toString()) : 'unmapped';
    }}
    let name = m.name || '';
    if (/^(?:memfd:)?frida-agent(?:-64)?\\.so$/.test(name)) name = 'frida-agent';
    else if (!KNOWN_MODS.has(name)) name = 'other-file';
    return name + '+' + addr.sub(m.base).toString();
  }} catch (e) {{
    return 'unknown';
  }}
}}
Process.setExceptionHandler(details => {{
  try {{
    const tid = Process.getCurrentThreadId();
    const frames = [];
    try {{
      const bt = Thread.backtrace(details.context, Backtracer.ACCURATE);
      for (let i = 0; i < bt.length && frames.length < 12; i++) frames.push(redactAddr(bt[i]));
    }} catch (_) {{}}
    let mem = null;
    if (details.memory) {{
      const a = details.memory.address;
      const cls = (!a || a.isNull()) ? 'null' : (a.compare(ptr(0x10000)) < 0 ? 'near-null' : 'non-null');
      mem = {{ op: details.memory.operation || 'unknown', addr_class: cls }};
    }}
    send({{
      kind: 'exception',
      type: String(details.type || 'unknown'),
      tid: tid,
      role: roleOf(tid),
      phase: currentPhase,
      pc: redactAddr(details.address),
      mem: mem,
      frames: frames,
    }});
  }} catch (_) {{}}
  return false;
}});

{setup}
function attachLibrary(mod) {{
  if (attached) return;
  attached = true;
  tidRole[Process.getCurrentThreadId()] = 'main';
  modBase = mod.base;
  modEnd = mod.base.add(mod.size);
  {attach}{_P1_HOOKS if cfg.get("p1_entries") else ""}{draw_hooks}

  Interceptor.attach(modBase.add(CFG.server_entry), {{
    onEnter() {{
      const tid = Process.getCurrentThreadId();
      if (!tidRole[tid]) tidRole[tid] = 'server#' + (++serverSeq);
      pushLife('server_enter');
    }},
    onLeave() {{ pushLife('server_leave'); }},
  }});

  if (CFG.bot_test) {{
    Interceptor.attach(modBase.add(CFG.bot_test.entry), {{
      onEnter() {{
        const tid = Process.getCurrentThreadId();
        if (!tidRole[tid]) tidRole[tid] = 'search#' + (++searchSeq);
        pushLife('search_enter');
      }},
      onLeave() {{ pushLife('search_leave'); }},
    }});
  }}

  for (let i = 0; i < CFG.sub_entries.length; i++) {{
    const ent = CFG.sub_entries[i];
    Interceptor.attach(modBase.add(ent.addr), {{
      onEnter(args) {{
        const tid = Process.getCurrentThreadId();
        pendingEventSub[tid] = safeUtf8(args[1], args[2].toUInt32());
      }},
      onLeave() {{ delete pendingEventSub[Process.getCurrentThreadId()]; }},
    }});
  }}

  if (CFG.polling_rx_entry) {{
    Interceptor.attach(modBase.add(CFG.polling_rx_entry), {{
      onEnter() {{
        const tid = Process.getCurrentThreadId();
        inPollingRx[tid] = (inPollingRx[tid] || 0) + 1;
      }},
      onLeave() {{
        const tid = Process.getCurrentThreadId();
        inPollingRx[tid] = Math.max(0, (inPollingRx[tid] || 1) - 1);
      }},
    }});
  }}

  if (CFG.resub_entry) {{
    Interceptor.attach(modBase.add(CFG.resub_entry), {{
      onEnter() {{
        const tid = Process.getCurrentThreadId();
        inResubscribe[tid] = (inResubscribe[tid] || 0) + 1;
      }},
      onLeave() {{
        const tid = Process.getCurrentThreadId();
        inResubscribe[tid] = Math.max(0, (inResubscribe[tid] || 1) - 1);
      }},
    }});
  }}

  if (IS_ORIG) {{
    Interceptor.attach(modBase.add(CFG.backend_sub_entry), {{
      onEnter(args) {{
        pendingBackendSub[Process.getCurrentThreadId()] = safeUtf8(args[1], args[2].toUInt32());
      }},
      onLeave() {{ delete pendingBackendSub[Process.getCurrentThreadId()]; }},
    }});
    for (let i = 0; i < ORIG_SHARED.length; i++) {{
      const fnRva = ORIG_SHARED[i];
      Interceptor.attach(modBase.add(fnRva), {{
        onEnter() {{
          const tid = Process.getCurrentThreadId();
          const st = sharedCallerStack[tid] || (sharedCallerStack[tid] = []);
          const ret = this.returnAddress;
          const rva = (ret.compare(modBase) >= 0 && ret.compare(modEnd) < 0) ? ret.sub(modBase).toUInt32() : 0;
          st.push([fnRva, rva]);
        }},
        onLeave() {{
          const st = sharedCallerStack[Process.getCurrentThreadId()];
          if (st && st.length) st.pop();
        }},
      }});
    }}
    for (let i = 0; i < ORIG_K0_SITES.length; i++) {{
      const s = ORIG_K0_SITES[i];
      Interceptor.attach(modBase.add(s.addr), function () {{
        const tid = Process.getCurrentThreadId();
        const k0 = this.context[s.reg].readU64().toString();
        const st = sharedCallerStack[tid];
        let caller = 0;
        if (st && st.length) {{
          for (let j = st.length - 1; j >= 0; j--) {{
            if (st[j][0] === s.fn) {{ caller = st[j][1]; break; }}
          }}
        }}
        const ev = pendingEventSub[tid] || pendingBackendSub[tid] || null;
        mapInits.push({{
          seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase,
          {p1_scope}k0: k0, delta: s.delta, site: s.addr, fn: s.fn, caller: caller,
          ev: ev, resub: Boolean(inResubscribe[tid]),
          polling_rx: Boolean(inPollingRx[tid]),
        }});
      }});
    }}
  }} else {{
    for (let i = 0; i < (CFG.backend_sub_entries || []).length; i++) {{
      const ent = CFG.backend_sub_entries[i];
      Interceptor.attach(modBase.add(ent.addr), {{
        onEnter(args) {{
          pendingBackendSub[Process.getCurrentThreadId()] = safeUtf8(args[1], args[2].toUInt32());
        }},
        onLeave() {{ delete pendingBackendSub[Process.getCurrentThreadId()]; }},
      }});
    }}
    for (let i = 0; i < REBUILT_CTOR_HOOKS.length; i++) {{
      const ch = REBUILT_CTOR_HOOKS[i];
      Interceptor.attach(modBase.add(ch.addr), {{
        onEnter() {{
          const tid = Process.getCurrentThreadId();
          const st = pendingCtorStack[tid] || (pendingCtorStack[tid] = []);
          st.push(ch.tag);
        }},
        onLeave() {{
          const st = pendingCtorStack[Process.getCurrentThreadId()];
          if (st && st.length) st.pop();
        }},
      }});
    }}
    if (REBUILT_RS_ADDRS.length > 0) {{
      for (let i = 0; i < REBUILT_RS_ADDRS.length; i++) {{
        const addr = REBUILT_RS_ADDRS[i];
        Interceptor.attach(modBase.add(addr), {{
          onEnter(args) {{
            const tid = Process.getCurrentThreadId();
            const k0 = args[0].readU64().toString();
            const bt = Thread.backtrace(this.context, Backtracer.FUZZY);
            const frames = [];
            for (let j = 0; j < bt.length && frames.length < 24; j++) {{
              const p = bt[j];
              if (p.compare(modBase) >= 0 && p.compare(modEnd) < 0) {{
                frames.push(p.sub(modBase).toUInt32());
              }}
            }}
            const ev = pendingEventSub[tid] || pendingBackendSub[tid] || null;
            const cs = pendingCtorStack[tid];
            const ctor = (cs && cs.length) ? cs[cs.length - 1] : null;
            mapInits.push({{
              seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase,
              {p1_scope}k0: k0, delta: 1, site: addr, frames: frames, ev: ev, ctor: ctor,
              resub: Boolean(inResubscribe[tid]),
              polling_rx: Boolean(inPollingRx[tid]),
            }});
          }},
        }});
      }}
    }} else {{
      for (let i = 0; i < REBUILT_SHARED.length; i++) {{
        const fnRva = REBUILT_SHARED[i];
        Interceptor.attach(modBase.add(fnRva), {{
          onEnter() {{
            const tid = Process.getCurrentThreadId();
            const st = sharedCallerStack[tid] || (sharedCallerStack[tid] = []);
            const ret = this.returnAddress;
            const rva = (ret.compare(modBase) >= 0 && ret.compare(modEnd) < 0) ? ret.sub(modBase).toUInt32() : 0;
            st.push([fnRva, rva]);
          }},
          onLeave() {{
            const st = sharedCallerStack[Process.getCurrentThreadId()];
            if (st && st.length) st.pop();
          }},
        }});
      }}
      for (let i = 0; i < REBUILT_K0_SITES.length; i++) {{
        const s = REBUILT_K0_SITES[i];
        Interceptor.attach(modBase.add(s.addr), function () {{
          const tid = Process.getCurrentThreadId();
          const basePtr = this.context[s.reg];
          const k0 = (s.off ? basePtr.add(s.off) : basePtr).readU64().toString();
          const st = sharedCallerStack[tid];
          let caller = 0;
          if (st && st.length) {{
            for (let j = st.length - 1; j >= 0; j--) {{
              if (st[j][0] === s.fn) {{ caller = st[j][1]; break; }}
            }}
          }}
          const ev = pendingEventSub[tid] || pendingBackendSub[tid] || null;
          mapInits.push({{
            seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase,
            {p1_scope}k0: k0, delta: s.delta, site: s.addr, fn: s.fn, caller: caller, ev: ev,
            resub: Boolean(inResubscribe[tid]),
            polling_rx: Boolean(inPollingRx[tid]),
            release: true,
          }});
        }});
      }}
    }}
  }}
}}

const libc = Process.getModuleByName('libc.so.6');
const dlopenPtr = Module.findGlobalExportByName('dlopen');
if (dlopenPtr) {{
  Interceptor.attach(dlopenPtr, {{
    onEnter(args) {{ this._path = args[0].isNull() ? '' : args[0].readUtf8String(); }},
    onLeave(retval) {{
      if (attached || retval.isNull() || !this._path) return;
      if (this._path.indexOf(CFG.lib_name) >= 0) {{
        const m = Process.findModuleByName(CFG.lib_name);
        if (m) attachLibrary(m);
      }}
    }},
  }});
}}

function gameCaller(addr, rolePrefix) {{
  return modEnd && addr.compare(modBase) >= 0 && addr.compare(modEnd) < 0 &&
    (!rolePrefix || roleOf(Process.getCurrentThreadId()).startsWith(rolePrefix));
}}

const gr = libc.findExportByName('getrandom');
if (gr) {{
  Interceptor.attach(gr, {{
    onEnter(args) {{
      if (args[1].toUInt32() === 16) {{
        if (!attached) {{
          const m = Process.findModuleByAddress(this.returnAddress);
          if (m && m.name === CFG.lib_name) {{
            attachLibrary(m);
          }}
        }}
        if (gameCaller(this.returnAddress, null)) {{
          this._buf = args[0];
          this._pin = Boolean(PIN_HASH && gameCaller(this.returnAddress, 'server#'));
        }}
      }}
    }},
    onLeave(r) {{
      if (this._buf && r.toInt32() === 16) {{
        if (this._pin) {{
          const b = [];
          for (let i = 0; i < 16; i++) b.push(parseInt(PIN_HASH.substr(i * 2, 2), 16));
          this._buf.writeByteArray(b);
        }}
        const k0 = this._buf.readU64().toString();
        const k1 = this._buf.add(8).readU64().toString();
        const tid = Process.getCurrentThreadId();
        entropyLog.push({{
          seq: seq++, kind: 'hash16', tid: tid, role: roleOf(tid), phase: currentPhase,
          pinned: this._pin, k0: k0, k1: k1,
        }});
      }}
    }},
  }});
}}

if (PIN_CHACHA) {{
  let draws = 0;
  const sc = libc.findExportByName('syscall');
  if (sc) {{
    Interceptor.attach(sc, {{
      onEnter(args) {{
        if (args[0].toInt32() !== 318 || args[2].toUInt32() !== 32) return;
        this.bot = Boolean(CFG.bot_test && gameCaller(this.returnAddress, 'search#'));
        if (this.bot || gameCaller(this.returnAddress, 'server#')) this._buf = args[1];
      }},
      onLeave(r) {{
        if (this._buf && r.toInt32() === 32) {{
          const input = this.bot ? CFG.bot_test.inputs[draws] : PIN_CHACHA;
          if (!input) throw new Error('unexpected extra search input');
          const b = [];
          for (let i = 0; i < 32; i++) b.push(parseInt(input.substr(i * 2, 2), 16));
          this._buf.writeByteArray(b);
          const tid = Process.getCurrentThreadId();
          if (this.bot) {{
            pushLife('search_input', {{ index: draws++, test_input: input }});
          }} else {{
            entropyLog.push({{ seq: seq++, kind: 'chacha32', tid: tid, role: roleOf(tid), phase: currentPhase }});
          }}
        }}
      }},
    }});
  }}
}}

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
          trace: {{ map_inits: mapInits, lifecycle: lifecycle, wire_frames: wireFrames, entropy: entropyLog }},
        }});
      }}
    }}
  }}
  if (stdoutCarry.length > 8192) stdoutCarry = stdoutCarry.slice(-1024);
}}

function feedWire(st, dir, fd, u8, tid) {{
  if (CFG.peek_handoff && dir === 'rx' && roleOf(tid) === 'main') st.main = true;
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
    {window}wireFrames.push({{ seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase, dir: dir, fd: fd, raw: txt,
      fd_epoch: fdEpoch ? (fdEpoch[fd] || 0) : undefined }});
    off += 2 + len;
  }}
  if (off > 0) st.buf = st.buf.slice(off);
}}

// Record completed I/O only. A closed descriptor can be reused by the next room.
const fdEpoch = CFG.handoff_probe || CFG.peek_handoff ? {{}} : null;
function hookWire(name, dir, buffers) {{
  const fn = libc.findExportByName(name);
  if (!fn) return;
  Interceptor.attach(fn, {{
    onEnter(args) {{
      const fd = args[0].toInt32();
      const len = args[2].toUInt32();
      if (name === 'write' && fd === 1 && len > 0 && len <= 65536) {{
        const ab = args[1].readByteArray(len);
        if (ab) scanStdout(new Uint8Array(ab));
        return;
      }}
      if (fd < 3 || !len || !gameCaller(this.returnAddress, null)) return;
      if (name === 'recv' && (args[3].toInt32() & 2)) return; // MSG_PEEK
      this._wire_fd = fd;
      this._wire_data = args[1];
      this._wire_len = len;
      this._wire_stream = buffers[fd] || (buffers[fd] = {{ buf: new Uint8Array(0), bad: 0 }});
    }},
    onLeave(ret) {{
      if (!this._wire_stream || this._wire_stream !== buffers[this._wire_fd]) return;
      const n = ret.toInt32();
      if (n <= 0 || n > this._wire_len || n > 65536) return;
      const ab = this._wire_data.readByteArray(n);
      if (ab) feedWire(this._wire_stream, dir, this._wire_fd, new Uint8Array(ab), Process.getCurrentThreadId());
    }},
  }});
}}

for (const name of ['write', 'send', 'sendto']) hookWire(name, 'tx', txBufs);
for (const name of ['read', 'recv']) hookWire(name, 'rx', rxBufs);
// Opt-in observation of one local Linux socket. These bytes do not enter the stream.
const peek = CFG.peek_handoff ? new SystemFunction(libc.getExportByName('recv'), 'long',
  ['int', 'pointer', 'ulong', 'int'], {{scheduling: 'exclusive'}}) : null;
const closeFn = libc.findExportByName('close');
if (fdEpoch && !closeFn) throw new Error('handoff needs the close observer');
if (closeFn) {{
  Interceptor.attach(closeFn, {{
    onEnter(args) {{
      const fd = args[0].toInt32();
      if (peek && currentPhase === 'm1_before_exit' && rxBufs[fd] && rxBufs[fd].main) {{
        const saved = this.errno;
        try {{
          const ptr = Memory.alloc(75);
          const ret = peek(fd, ptr, 75, 0x42); // MSG_DONTWAIT | MSG_PEEK
          const n = Number(ret.value);
          const bytes = n > 0 ? Array.from(new Uint8Array(ptr.readByteArray(n))) : [];
          pushLife('unread_tail', {{fd: fd, fd_epoch: fdEpoch[fd] || 0,
                                  n: n, errno: n < 0 ? ret.errno : 0, bytes: bytes}});
        }} finally {{
          this.errno = saved;
        }}
      }}
      if (fdEpoch && (txBufs[fd] || rxBufs[fd])) fdEpoch[fd] = (fdEpoch[fd] || 0) + 1;
      delete txBufs[fd];
      delete rxBufs[fd];
    }},
  }});
}}

rpc.exports = {{
  flush() {{
    return {{ map_inits: mapInits, lifecycle: lifecycle, wire_frames: wireFrames, entropy: entropyLog }};
  }},
}};
"""


class TraceFailure(ValueError):
    """A failed child run with a redacted diagnostic suitable for CLI output."""


# Expand only closed sets from the local driver. Never echo arbitrary output.
_SCENARIOS = {s.name for s in scenarios_list(include_tier3=True, include_extended=True)}
_MARKS = set(re.findall(r'\bmark\("([a-z0-9_]+)"\)', CUSTOM_DRIVER))
_MARKS.update(
    prefix + suffix for prefix in ("m1", "m2", "mp")
    for suffix in re.findall(r'\bmark\((?:match_tag|tag) \+ "(_[a-z0-9_]+)"\)', CUSTOM_DRIVER)
)
_SKIP_MARKS = {*SKIP_MARKS, "scenario_abort"}
_MARKS.update(f"camp_level_{i}_{step}" for i in (0, 6, 7, 8)
              for step in ("select", "start", "before_exit", "exited"))
_MODULES = {
    "libgw2_rebuild.so", "libgraphwarrust.so", "Graphwar.x86_64",
    "Godot_v4.7.2-stable_linux.x86_64", "libc.so.6", "libm.so.6",
    "libgcc_s.so.1", "libstdc++.so.6", "ld-linux-x86-64.so.2",
}


def _exec_maps(pid: int) -> list:
    # Keep only this child's executable spans in memory. Both Rust ELFs have
    # p_vaddr != p_offset for .text, so use the image's offset-zero mapping.
    bases, spans = {}, []
    try:
        with open(f"/proc/{pid}/maps", encoding="utf-8", errors="replace") as maps:
            for row in maps:
                span, perms, offset, dev, inode, *path = row.split(None, 5)
                lo, hi = (int(v, 16) for v in span.split("-"))
                if inode != "0" and int(offset, 16) == 0:
                    bases[dev, inode] = lo
                if "x" not in perms:
                    continue
                name = Path(path[0].rstrip().removesuffix(" (deleted)")).name if path else ""
                if re.fullmatch(r"(?:memfd:)?frida-agent(?:-64)?\.so", name):
                    name = "frida-agent"
                elif name not in _MODULES:
                    name = "other-file" if inode != "0" else "anonymous"
                base = bases.get((dev, inode))
                spans.append((lo, hi, name if base else name + "-map", base or lo))
    except (OSError, ValueError):
        return []
    return spans


# A reported fault makes a run inconclusive even if the child later sends
# final_trace. This is not evidence that the process terminated abnormally.
_FAULTS = {"abort", "access-violation", "illegal-instruction", "stack-overflow", "arithmetic"}
_EXCEPTION_MODULES = _MODULES | {"frida-agent", "other-file", "anonymous"}


class _FailureContext:
    def __init__(self, scenario_name):
        self.marks = _SKIP_MARKS if scenario_name == "p4_same_room_skip" else _MARKS
        self.carry = {1: b"", 2: b""}
        self.mark = "unseen"
        self.stdout_marks = []
        self.signal = None
        self.first_error = None
        self.pending_tabs = (
            ("FacesContainer", "HatsScroll", "SkinsContainer")
            if scenario_name == "p5_client_screens" else ()
        )
        self.maps, self.snapshot = [], "unavailable"
        self.frames = []
        self.exception = None

    def record_exception(self, payload):
        if not isinstance(payload, dict):
            return
        kind = payload.get("type")
        kind = kind if kind in (
            "abort", "access-violation", "guard-page", "illegal-instruction",
            "stack-overflow", "arithmetic", "breakpoint", "single-step", "system",
        ) else "unknown"
        if self.exception is not None and (self.exception["type"] in _FAULTS or kind not in _FAULTS):
            return
        role = payload.get("role")
        if not (isinstance(role, str) and re.fullmatch(r"(?:main|server#\d+|search#\d+|tid:\d+)", role)):
            role = "unknown"
        phase = payload.get("phase")
        if not (isinstance(phase, str) and (phase == "pre_dlopen" or phase in self.marks)):
            phase = "unknown"

        def known_location(value):
            if not isinstance(value, str):
                return False
            if value in ("null", "unknown", "unmapped"):
                return True
            module, _, offset = value.partition("+")
            return module in _EXCEPTION_MODULES and re.fullmatch(r"0x[0-9a-f]{1,16}", offset) is not None

        pc = payload.get("pc")
        pc = pc if known_location(pc) else "unknown"
        mem = payload.get("mem")
        mem_text = None
        if isinstance(mem, dict):
            op = mem.get("op")
            op = op if op in ("read", "write", "execute") else "unknown"
            ac = mem.get("addr_class")
            ac = ac if ac in ("null", "near-null", "non-null") else "unknown"
            mem_text = f"{op}:{ac}"
        raw_frames = payload.get("frames")
        bt = []
        if isinstance(raw_frames, list):
            for entry in raw_frames[:12]:
                if known_location(entry):
                    bt.append(entry)
        self.exception = dict(type=kind, role=role, phase=phase, pc=pc, mem=mem_text, frames=bt)

    @property
    def diagnostic_failed(self):
        return self.first_error is not None or (
            self.exception is not None and self.exception["type"] in _FAULTS
        )

    def feed(self, pid, fd, data):
        # stdout and stderr can interleave in the middle of a marker or frame.
        *lines, tail = (self.carry[fd] + data).split(b"\n")
        self.carry[fd] = tail[:2048]
        for raw in lines:
            line = raw.decode("utf-8", "replace").removesuffix("\r")
            # Only keep fixed categories. Engine errors can include player data or local paths.
            clean = ANSI.sub("", line).strip()
            if self.first_error is None and FATAL.search(clean):
                kind = "engine"
                for token, category in (
                    ("SCRIPT ERROR:", "script"),
                    ("[panic ", "panic"),
                    ("panicked", "panic"),
                    ("MISSING button", "missing-button"),
                    ("triangulat", "triangulation"),
                    ("RID allocation", "rid-leak"),
                    ("resources still in use", "resources"),
                    ("signal ", "signal"),
                ):
                    if token in clean:
                        kind = category
                        break
                self.first_error = (self.mark, fd, kind)
            if fd == 1 and line.startswith("PLAYER_TAB "):
                if self.pending_tabs and line == "PLAYER_TAB " + self.pending_tabs[0]:
                    self.pending_tabs = self.pending_tabs[1:]
                else:
                    self.first_error = self.first_error or (self.mark, fd, "tab-sequence")
            if fd == 1 and line.startswith("PHASE_MARK ") and line[11:] in self.marks:
                self.mark = line[11:]
                self.stdout_marks.append(self.mark)
                if (self.mark == "boot_ready" or not self.maps) and self.signal is None:
                    self._snapshot(pid, self.mark)
            match = re.fullmatch(r"(?:\w+: )?(?:Program crashed )?with signal (\d{1,2})", line.strip())
            if match and self.signal is None:
                self.signal = int(match[1])
                self._snapshot(pid, "signal")
            elif len(self.frames) < 12 and line.lstrip().startswith("["):
                # Match both unsymbolized (`- [0x...]`) and symbolized (`[N] <hex> (<mod>+<off>) - <sym>`)
                # Godot 4.7.2 crash lines, always resolving via /proc/<pid>/maps without echoing paths.
                frame = (
                    re.fullmatch(r"\s*\[(\d{1,3})\] .* - \[0x([\da-fA-F]{1,16})\]\s*", line)
                    or re.fullmatch(r"\s*\[(\d{1,3})\] (?:0x)?([\da-fA-F]{4,16}) \([^)]*\) - .+", line)
                )
                if frame:
                    pc = int(frame[2], 16)
                    location = next((f"{name}+{pc - base:#x}" for lo, hi, name, base in self.maps
                                     if lo <= pc < hi and 0 < base <= pc < base + 2**32), "unknown")
                    self.frames.append(f"#{frame[1]}={location}")
                driver = re.fullmatch(r"\s*\[\d+\] run_scenario \(.*[/\\]driver\.gd:(\d{1,4})\)", line)
                if driver:
                    self.frames.append(f"run_scenario:driver.gd:{driver[1]}")

    def _snapshot(self, pid, when):
        spans = _exec_maps(pid)
        if spans:
            self.maps, self.snapshot = spans, when

    def summary(self):
        status = "signal=unseen"
        if self.signal is not None:
            try:
                kind = signal.Signals(self.signal).name
            except ValueError:
                kind = "unknown"
            status = f"with signal {self.signal} ({kind})"
        base = f"{status} maps={self.snapshot} frames=[{', '.join(self.frames)}]"
        if self.exception is not None:
            ex = self.exception
            mem = f",mem={ex['mem']}" if ex["mem"] else ""
            bt = ", ".join(ex["frames"])
            return f"{base} exception={ex['type']}@{ex['pc']}(role={ex['role']},phase={ex['phase']}{mem},bt=[{bt}])"
        return base


def run_traced(
    target: str,
    scenario_cfg: dict,
    client_dir: Path,
    stage: Path,
    *,
    pin_hash: str = SEED_A,
    pin_chacha: str = CHACHA_PIN,
    bot_test: tuple[int, tuple[str, ...] | list[str]] | None = None,
    seed_campaign_save: str | None = None,
    seed_replay: Path | None = None,
    timeout_s: float = 150.0,
    p1_tail: bool = False,
    rematch_polygons: bool = False,
    scenario_name: str | None = None,
) -> dict:
    ensure_loopback_only()
    orig_sites, orig_fdes = extract_orig_k0_sites(ORIG_SO)
    rebuilt_rs_addrs: list[int] = []
    rebuilt_syms: list[tuple[int, int, str]] = []
    rebuilt_ctor_hooks: list[dict] = []
    release_fn_names: dict[int, str] = {}
    release_site_ranks: dict[int, int] = {}

    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        work_dir = Path(tmp)
        if target == "original":
            argv_prefix, _meta, hook_cfg = stage_target(target, client_dir, stage, True, False)
            hooks = hook_cfg["hooks"]
            cfg = dict(
                target="original",
                lib_name=hook_cfg["lib_name"],
                server_entry=hooks["server_thread"],
                sub_entries=[dict(addr=hooks["event_sub_enter"], name="orig_sub")],
                resub_entry=ORIG_RESUB_FN,
                polling_rx_entry=ORIG_FORCE_UPDATE_CB_FN,
                backend_sub_entry=hooks["backend_sub_enter"],
                orig_k0_sites=orig_sites,
                orig_shared_callers=sorted(ORIG_SHARED_CALLER_FNS),
                pin_hash=pin_hash,
                pin_chacha=pin_chacha,
            )
        else:
            so_path = client_dir / "libgw2_rebuild.so"
            rebuilt_rs_addrs, rebuilt_syms, rebuilt_ctor_hooks, resub_addr = resolve_rebuilt_rs_sites(so_path)
            polling_rx_addr = resolve_rebuilt_force_update_cb(so_path)
            is_release = not rebuilt_rs_addrs
            argv_prefix, _meta, hook_cfg = stage_target(target, client_dir, stage, True, is_release)
            if is_release:
                hooks = resolve_rebuilt_release_hooks(so_path)
                rebuilt_k0_sites, release_fn_names = extract_rebuilt_release_k0_sites(so_path)
                rebuilt_shared_callers = sorted({
                    s["fn"] for s in rebuilt_k0_sites
                    if "new_cyclic" in release_fn_names.get(s["fn"], "")
                })
                release_site_ranks = release_site_ordinals(rebuilt_k0_sites)
            else:
                hooks = hook_cfg["hooks"]
                rebuilt_k0_sites = []
                rebuilt_shared_callers = []
            cfg = dict(
                target="rebuilt",
                lib_name=hook_cfg["lib_name"],
                server_entry=hooks["server_thread"],
                sub_entries=[dict(addr=hooks["event_sub_enter"], name="reb_sub")],
                resub_entry=resub_addr,
                polling_rx_entry=polling_rx_addr,
                backend_sub_entries=resolve_rebuilt_backend_subs(so_path),
                rebuilt_rs_addrs=rebuilt_rs_addrs,
                rebuilt_k0_sites=rebuilt_k0_sites,
                rebuilt_shared_callers=rebuilt_shared_callers,
                rebuilt_ctor_hooks=[] if is_release else rebuilt_ctor_hooks,
                pin_hash=pin_hash,
                pin_chacha=pin_chacha,
            )
        draw_events = []
        if rematch_polygons:
            from rematch_polygons import probe_entries, report
            require(__debug__ and scenario_name == "p3_bot4_rematch", "rematch scenario required")
            cfg.update(probe_entries(target, client_dir))
        if p1_tail:
            cfg["p1_entries"] = _p1_entries(target, orig_fdes, rebuilt_syms)
        if bot_test:
            cfg["bot_test"] = dict(entry=bot_test[0], inputs=list(bot_test[1]))

        if mode := scenario_cfg.get("handoff_probe"):
            require(scenario_name == "p3_bot_case1" and scenario_cfg["wait_for_bot_handoff"],
                    "unexpected handoff observation")
            cfg["handoff_probe"] = mode
            cfg["peek_handoff"] = mode in ("peek", "delay")

        echo = None
        if scenario_cfg.get("handoff_stack"):
            from hashmap_echo_stack import prepare
            require(scenario_name == "p3_bot_case1" and scenario_cfg.get("handoff_probe")
                    and bot_test and not p1_tail, "unexpected stack observation")
            image = ORIG_SO if target == "original" else client_dir / "libgw2_rebuild.so"
            echo = prepare(image, target, cfg)

        script_path = work_dir / "driver.gd"
        script_path.write_text(CUSTOM_DRIVER, encoding="utf-8")
        home_dir = work_dir / "home"
        env = make_isolated_env(home_dir, target, scenario_cfg, seed_campaign_save, seed_replay)
        argv = [
            *argv_prefix,
            "--headless",
            "--max-fps", "60",
            "--quit-after", str(int(60 * timeout_s)),
            "--script", str(script_path),
            "--",
            "--broker-address=127.0.0.1:9",
            "--crash-report-address=127.0.0.1:9",
        ]

        dev = frida.get_local_device()
        done_evt = threading.Event()
        detached_evt = threading.Event()
        pushed_trace: list[dict | None] = [None]
        pushed_done = [False]
        script_errors: list[str] = []
        if scenario_name not in _SCENARIOS:
            scenario_name = "p4_same_room_skip" if scenario_cfg.get("scenario") == "same_room_skip" else "unknown"
        context = _FailureContext(scenario_name)
        detach_reason = "unseen"
        crash_reported = timed_out = kill_requested = False
        pid_box: list[int | None] = [None]

        closed_pipes = set()
        drained = threading.Event()

        def on_output(pid, fd, data):
            if pid_box[0] is not None and pid_box[0] == pid and fd in (1, 2):
                if data:
                    context.feed(pid, fd, data)
                else:
                    if context.carry[fd] and not context.carry[fd].startswith(b"PHASE_MARK "):
                        context.feed(pid, fd, b"\n")
                    closed_pipes.add(fd)
                    if len(closed_pipes) == 2:
                        drained.set()

        def on_detached(reason, crash=None):
            nonlocal detach_reason, crash_reported
            detach_reason = reason if reason in (
                "application-requested", "process-replaced", "process-terminated",
                "connection-terminated", "device-lost",
            ) else "other"
            crash_reported = crash is not None
            detached_evt.set()

        dev.on("output", on_output)
        session = None
        try:
            pid = dev.spawn(argv, env=env, cwd=str(work_dir), stdio="pipe")
            pid_box[0] = pid
            session = dev.attach(pid)
            session.on("detached", on_detached)
            script = session.create_script(build_agent_js(cfg), runtime="v8")

            def on_msg(message, _data):
                if message.get("type") == "error":
                    error = message.get("stack") or message.get("description")
                    # Frida descriptions can include addresses, script paths and input.
                    label = "bad hook <path>" if isinstance(error, str) and re.search(r"[/\\]", error) else "bad hook"
                    line = message.get("lineNumber")
                    script_errors.append(f"{label} line={line}" if type(line) is int and 0 < line < 10000 else label)
                elif message.get("type") == "send":
                    p = message.get("payload")
                    if rematch_polygons and isinstance(p, dict) and p.get("kind") in ("drawer", "rejection"):
                        draw_events.append(p)
                    if isinstance(p, dict) and p.get("kind") == "exception":
                        context.record_exception(p)
                        return
                    if isinstance(p, dict) and p.get("kind") == "final_trace":
                        if done_evt.is_set():
                            script_errors.append("duplicate final trace")
                            return
                        pushed_trace[0] = p.get("trace")
                        pushed_done[0] = p.get("done") is True
                        done_evt.set()

            script.on("message", on_msg)
            script.load()
            dev.resume(pid)
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline and not detached_evt.is_set() and not done_evt.is_set():
                time.sleep(0.02)
            if done_evt.is_set():
                trace = pushed_trace[0]
                timed_out = not detached_evt.wait(timeout=3.0)
            else:
                timed_out = not detached_evt.is_set()
                trace = pushed_trace[0] or (script.exports_sync.flush() if not detached_evt.is_set() else None)
        finally:
            if pid_box[0] is not None and not detached_evt.is_set():
                kill_requested = True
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
            if detach_reason == "process-terminated" and not kill_requested:
                # Frida can deliver the final stderr chunk just after detaching.
                drained.wait(timeout=0.5)
            try:
                dev.off("output", on_output)
            except Exception:
                pass

    # Frida's detached event has no exit status. A marker cannot replace final_trace.
    if rematch_polygons and not report(target, draw_events):
        script_errors.append("missing drawing evidence or rejected geometry")
    stage_info = f"scenario={scenario_name} last_stdout_mark={context.mark} "
    if not (pushed_done[0] and not script_errors and trace is not None
            and detach_reason == "process-terminated" and not timed_out and not kill_requested
            and drained.is_set() and not crash_reported and context.signal is None
            and not context.diagnostic_failed and not context.pending_tabs):
        raise TraceFailure(
            f"{target} run failed: done={pushed_done[0]} {stage_info}"
            f"final_trace={done_evt.is_set()} trace_present={trace is not None} "
            f"timed_out={timed_out} kill_requested={kill_requested} detached={detach_reason} "
            f"crash_reported={crash_reported} returncode=unknown "
            f"diagnostic_failed={context.diagnostic_failed} first_error={context.first_error} "
            f"missing_tabs={len(context.pending_tabs)} "
            f"drained={drained.is_set()} errs={script_errors} {context.summary()}"
        )
    if scenario_name in ("p1_mid", "p4_same_room_skip"):
        try:
            check_room_capture(trace, context.stdout_marks, cfg.get("p1_entries"),
                               name=scenario_name, pin_hash=pin_hash)
        except ValueError as exc:
            raise TraceFailure(f"{target} {scenario_name} capture failed: {exc}") from None
        except (KeyError, TypeError, AttributeError) as exc:
            raise TraceFailure(f"{target} {scenario_name} malformed capture: {type(exc).__name__}") from None
    data = annotate_and_verify(
        target, trace, orig_fdes, rebuilt_syms, release_fn_names, release_site_ranks
    )
    if echo:
        data["echo_paths"] = (echo, [e for e in trace["map_inits"] if e.get("echo_path")])
    return data


def check_remote_setup(trace: dict) -> None:
    """Use the remote process's own event order, independent of host speed."""
    marks = [row["seq"] for row in trace["lifecycle"]
             if row["kind"] == "phase_mark" and row["tag"] == "remote_in_setup"]
    states = []
    for frame in trace["wire_frames"]:
        if frame["dir"] == "rx":
            payload = json.loads(frame["raw"])
            if isinstance(payload, dict) and "GameStateInfo" in payload:
                states.append((frame["seq"], payload["GameStateInfo"]["game_state"]))
    require(len(marks) == 1 and [state for _, state in states] == ["Setup", "WaitingForFunctions"]
            and states[0][0] < marks[0] < states[1][0],
            "remote needs Setup < remote_in_setup < WaitingForFunctions")


def run_two_process_traced(
    target: str,
    client_dir: Path,
    stage: Path,
    *,
    host_cfg_base: dict | None = None,
    remote_cfg_base: dict | None = None,
    pin_hash: str = SEED_A,
    pin_chacha: str = CHACHA_PIN,
    turn_mode: str = "seq",
    soldiers: int = 2,
    timeout_s: float = 120.0,
    scenario_name: str = "p2_two_process_remote",
) -> dict[str, dict]:
    """Run host + remote client processes concurrently over loopback with independent Frida tracing."""
    ensure_loopback_only()
    with tempfile.TemporaryDirectory(dir=stage, prefix="two-proc-") as tmp:
        ip_file = Path(tmp) / "host_ip.txt"
        host_cfg = dict(host_cfg_base or HOST, turn_mode=turn_mode, soldiers=soldiers, write_ip_file=str(ip_file))
        remote_cfg = dict(remote_cfg_base or REMOTE, read_ip_file=str(ip_file))
        if host_cfg["scenario"] == "p2_remote_host":
            ack = str(Path(tmp) / "remote_setup.ack")
            host_cfg["read_setup_ack"] = remote_cfg["write_setup_ack"] = ack
        results: dict[str, dict] = {}
        errors: list[tuple[str, BaseException]] = []

        def worker(role_name: str, cfg: dict) -> None:
            try:
                results[role_name] = run_traced(
                    target, cfg, client_dir, stage, scenario_name=scenario_name,
                    pin_hash=pin_hash, pin_chacha=pin_chacha, timeout_s=timeout_s,
                )
            except BaseException as exc:
                errors.append((role_name, exc))

        t_host = threading.Thread(target=worker, args=("host", host_cfg))
        t_remote = threading.Thread(target=worker, args=("remote", remote_cfg))
        t_host.start()
        t_remote.start()
        t_host.join()
        t_remote.join()
        if errors:
            role_name, exc = errors[0]
            error = TraceFailure if isinstance(exc, TraceFailure) else RuntimeError
            raise error(f"two-process {target}/{role_name} failed: {exc}") from exc
        if host_cfg["scenario"] == "p2_remote_host":
            check_remote_setup(results["remote"])
    return results
