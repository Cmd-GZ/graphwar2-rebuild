"""Embedded Frida JS agent and headless Godot driver templates for id_lifetime_probe.py."""
from __future__ import annotations

import json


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
const lastTicks = {{}};
const tickCalls = {{}};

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
let modEnd = null;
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
  modEnd = modBase.add(mod.size);
  if (!CFG.wire_only) counterPtr = modBase.add(CFG.counter_rva);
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

  if (CFG.trace_ticks) {{
    // Only retain the value, never a pointer to a clock from a previous room.
    Interceptor.attach(modBase.add(H.tick), {{
      onEnter(args) {{
        this.clock = args[0].add(64);
        this.before = this.clock.readU32();
      }},
      onLeave() {{
        const after = this.clock.readU32();
        if (after !== ((this.before + 1) >>> 0)) throw new Error('unexpected tick layout');
        lastTicks[this.threadId] = after;
        // The clock can be resynchronized between calls. Count observed returns per thread.
        tickCalls[this.threadId] = (tickCalls[this.threadId] || 0) + 1;
      }},
    }});
  }}

  if (CFG.bot_test) {{
    // Only the local search worker may use this separate set of test inputs.
    Interceptor.attach(modBase.add(CFG.bot_test.entry), {{
      onEnter() {{
        const tid = Process.getCurrentThreadId();
        if (threadRoles[tid]) throw new Error('expected a separate search worker');
        threadRoles[tid] = 'search';
        pushLife('search_enter');
      }},
      onLeave() {{
        pushLife('search_leave');
        delete threadRoles[Process.getCurrentThreadId()];
      }},
    }});
  }}

  if (H.execute_results && (!CFG.wire_only || CFG.trace_ticks)) {{
    Interceptor.attach(modBase.add(H.execute_results), {{
      onEnter() {{ pushLife('execute_results_enter', {{last_tick: lastTicks[this.threadId]}}); }},
      onLeave() {{ pushLife('execute_results_leave'); }},
    }});
  }}

  if (CFG.wire_only) return;

  for (const [what, addr] of Object.entries(CFG.registration_sites || {{}})) {{
    Interceptor.attach(modBase.add(addr), function () {{
      if (roleOf(Process.getCurrentThreadId()).startsWith('server#')) {{
        pushLife('registration_' + what);
      }}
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

  if (MODE === 'original') {{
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
    // Only older rebuilds have per-closure backend entries.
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
          const effType = args[CFG.effect_type_arg].toUInt32() & 0xff;
          if (effType > 3) throw new Error('Unknown effect type ' + effType);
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

// Restrict test data to callers inside the game on known simulation threads.
function gameCaller(addr, role) {{
  return modEnd && addr.compare(modBase) >= 0 && addr.compare(modEnd) < 0 &&
    roleOf(Process.getCurrentThreadId()).startsWith(role);
}}
if (PIN_HASH) {{
  const gr = libc.findExportByName('getrandom');
  if (gr) {{
    Interceptor.attach(gr, {{
      onEnter(args) {{
        if (args[1].toUInt32() === 16 && gameCaller(this.returnAddress, 'server#')) this._buf = args[0];
      }},
      onLeave(r) {{
        const n = r.toInt32();
        if (this._buf && n === 16) {{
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
  let draws = 0;
  const sc = libc.findExportByName('syscall');
  if (sc) {{
    Interceptor.attach(sc, {{
      onEnter(args) {{
        if (args[0].toInt32() !== 318 || args[2].toUInt32() !== 32) return;
        this.bot = CFG.bot_test && gameCaller(this.returnAddress, 'search');
        if (this.bot || gameCaller(this.returnAddress, 'server#')) this._buf = args[1];
      }},
      onLeave(r) {{
        if (this._buf && r.toInt32() === 32) {{
          const input = this.bot ? CFG.bot_test.inputs[draws] : PIN_CHACHA;
          if (!input) throw new Error('unexpected extra search input');
          const b = [];
          for (let i = 0; i < 32; i++) b.push(parseInt(input.substr(i * 2, 2), 16));
          this._buf.writeByteArray(b);
          if (this.bot) {{
            pushLife('search_input', {{ index: draws++, test_input: input }});
          }} else {{
            entropyLog.push({{ kind: 'chacha32', tid: Process.getCurrentThreadId(), role: roleOf(Process.getCurrentThreadId()), t_ms: nowNs() }});
          }}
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

// A completed call belongs to the descriptor generation seen at entry.
const wireEpochs = CFG.trace_ticks ? {{}} : null;
function wireEpoch(fd) {{
  return wireEpochs ? (wireEpochs[fd] || 0) : undefined;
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
      fd_epoch: wireEpoch(fd),
      raw: txt,
      last_tick: lastTicks[tid],
      tick_call: tickCalls[tid],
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
      this._epoch = wireEpoch(fd);
      this._buf = args[1];
      this._tid = Process.getCurrentThreadId();
    }},
    onLeave(retval) {{
      if (this._fd <= 2 || this._epoch !== wireEpoch(this._fd)) return;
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
      this._epoch = wireEpoch(this._fd);
      this._buf = args[1];
      this._skip = (name === 'recv' && ((args[3].toUInt32() & 2) !== 0)); // ignore MSG_PEEK
    }},
    onLeave(retval) {{
      if (this._skip || this._epoch !== wireEpoch(this._fd)) return;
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
if (wireEpochs && !closePtr) throw new Error("paired trace requires close");
if (closePtr) {{
  Interceptor.attach(closePtr, {{
    onEnter(args) {{
      const fd = args[0].toInt32();
      if (fd > 2) {{
        if (wireEpochs) wireEpochs[fd] = wireEpoch(fd) + 1;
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

func wait_for_bot_handoff(settle_frames: int) -> bool:
	var field := screen_node("PlayScreen").find_child("GraphwarFunctionInput", true, false) as LineEdit
	var saw_bot := false
	for _i in range(3600):
		if not field.editable:
			saw_bot = true
		elif saw_bot:
			# Record how long the observer waited for trailing notifications.
			await wait_frames(settle_frames)
			return true
		await process_frame
	push_error("TIMEOUT waiting for the local input after the bot turn")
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

func do_play_until_end(match_tag: String, max_frames: int = 10800) -> bool:
	var fire_every := int(cfg.get("fire_interval_frames", 45))
	var attempts := 0
	for f in range(max_frames):
		if is_screen_visible("EndGamePopUp"):
			mark(match_tag + "_endgame_popup")
			return true
		if is_screen_visible("GameSetup") and f > 30:
			push_error("Unexpected return to GameSetup before EndGamePopUp in " + match_tag)
			mark("scenario_abort")
			await wait_frames(10)
			return false
		if fire_every > 0 and f > 20 and (f % fire_every == 0):
			fire_formula(aim_formula(attempts))
			attempts += 1
		await process_frame
	push_error("TIMEOUT waiting for EndGamePopUp in " + match_tag + " input_attempts=" + str(attempts))
	mark("scenario_abort")
	await wait_frames(10)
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
			var exit_screen := str(cfg.get("first_exit_screen", "")) if m == 1 else ""
			if exit_screen in ["GameSetup", "EndGamePopUp"]:
				if not await wait_screen("EndGamePopUp", 2400): quit(1); return
				if exit_screen == "GameSetup":
					if not await wait_screen("GameSetup", 900): quit(1); return
				else:
					# Keep the two saves in different Unix seconds.
					await create_timer(1.25).timeout
					if not is_screen_visible("EndGamePopUp"): quit(1); return
				mark(tag + "_exit_from_" + exit_screen)
			elif m == 1 and cfg.get("wait_for_bot_handoff", false):
				if not await wait_for_bot_handoff(int(cfg.get("handoff_frames", 5))): quit(1); return
			elif int(cfg.get("wait_frames_in_play", 0)) > 0:
				await wait_frames(int(cfg.get("wait_frames_in_play", 0)))
			else:
				await wait_frames(wait_f if m == 1 else int(cfg.get("later_wait_frames", wait_f)))
			mark(tag + "_before_exit")
			if exit_screen == "GameSetup":
				press_key(screen_node("GameSetup"), "exit_game_setup")
			else:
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
		if cfg.has("write_setup_ack"):
			if not is_screen_visible("GameSetup"):
				push_error("Remote left GameSetup before acknowledging it")
				quit(1); return
			var ack := FileAccess.open(str(cfg["write_setup_ack"]), FileAccess.WRITE)
			if not ack:
				push_error("Could not acknowledge remote GameSetup")
				quit(1); return
			ack.close()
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
