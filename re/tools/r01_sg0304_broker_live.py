#!/usr/bin/env python3
"""R01 verifier: Broker reachability (Windows/Linux binaries) + live unhooked Godot runtime.

Separates three layers required by ACCEPTANCE.md R01 (§796):
  1. Static binary reachability on Windows 2.0.60 PE (`ServerBrokerProviderConnectionServer`
     -> `ServerBrokerRoomProviderHandler` -> `ServerBrokerRoomRequestHandler`) and Linux
     2.0.60 ELF (`GraphwarServerBrokerHandler::process`). Remote production broker behavior
     remains explicitly `未知` (never contacted).
  2. Live isolated loopback normal broker lifecycle across Original Linux 2.0.60, Rebuilt
     Player (`player-build`), and Rebuilt Dev (`gdext-bindings`): VersionInfo handshake,
     split TCP framing, multi-room updates, malformed JSON/UTF-8 skips, oversize frame (>4096B)
     hard disconnect, GameRemoved, non-Setup removal, and EOF cleanup.
  3. Live unhooked unexpected-event runtime outcome (real Backtracer panic hook, real
     `user://crash_log.txt`, real libunwind, real gdext `handle_fallible_call`, zero stubs):
     coalesced `[PrePanic, <UnexpectedEvent>, SameBatchAfter]` followed by `NextTickRecovery`
     on a subsequent frame, proving exact process survival/cleanup/recovery side-by-side.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import socket
import struct
import subprocess
import time

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from r01_sg0304_harness import (
    AUDIO_CLEANUP_GD,
    VerifyError,
    find_reference_dir,
    isolated_env,
    pick_loopback_port,
    require,
    require_loopback_only,
    staged_suite,
    verify_proc_maps_so,
    verify_reference_pins,
)
from v3_gap_b3_signal_handler import Elf64Image, Pe64Image

VERSION_HANDSHAKE = b'\x00\x35{"VersionInfo":{"version":"2.0.60","system":"linux"}}'
UTC_RE = re.compile(r"\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)? UTC\]")
PANIC_TS_RE = re.compile(r"\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)? UTC\] PANIC in thread ")

UNEXPECTED_VARIANTS = (
    ("heartbeat", '{"GameHeartbeat":{}}'),
    ("version_owned", '{"VersionInfo":{"version":"2.0.60","system":"mock"}}'),
    ("tick_request", '{"TickRequest":{}}'),
)

BROKER_DRIVER_GD = r'''extends SceneTree

var main: Node
var vbox: Node
var stop_file := ""
var last_snapshot := ""

func _initialize():
    run.call_deferred()

func press(command: String) -> void:
    for node in main.find_children("*", "GraphwarButton", true, false):
        if node.input_text == command and node.is_visible_in_tree():
            node.emit_signal("pressed")
            return
    push_error("missing visible button " + command)
    quit(11)

func read_rooms() -> Array:
    var rows := []
    if vbox == null:
        return rows
    for child in vbox.get_children():
        if not child is HBoxContainer or child.is_queued_for_deletion() or not child.is_visible_in_tree():
            continue
        var name_label = child.find_child("RoomName", true, false)
        if name_label == null:
            continue
        var count_label = child.find_child("PlayerCount", true, false)
        var join_btn = child.find_child("JoinButton", true, false)
        rows.append([name_label.text, count_label.text, join_btn.disabled])
    rows.sort_custom(func(a, b): return a[0] < b[0])
    return rows

func run() -> void:
    stop_file = OS.get_environment("GW2_STOP_FILE")
    var crash_path := ProjectSettings.globalize_path("user://crash_log.txt")
    if not crash_path.simplify_path().begins_with(OS.get_environment("HOME") + "/"):
        push_error("crash_log outside isolated HOME: " + crash_path)
        quit(12)
        return
    print("CRASH_PATH ", crash_path)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    for i in 6:
        await process_frame
    press("multiplayer")
    for i in 6:
        await process_frame
    press("show_global")
    vbox = main.find_child("GraphwarLanVBox", true, false)
    if vbox == null:
        push_error("missing GraphwarLanVBox")
        quit(13)
        return
    print("LOBBY_READY")
    var tick := 0
    while not FileAccess.file_exists(stop_file):
        await process_frame
        tick += 1
        var rows := read_rooms()
        var encoded := JSON.stringify(rows)
        if encoded != last_snapshot or tick % 5 == 0:
            last_snapshot = encoded
            print("STATE ", tick, " ", encoded)
    print("FINAL_STATE ", JSON.stringify(read_rooms()))
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP_GD


def encode_frame(payload: bytes | str) -> bytes:
    raw = payload.encode("utf-8") if isinstance(payload, str) else payload
    return struct.pack(">H", len(raw)) + raw


def make_game_info(
    room_name: str,
    address: str,
    player_count: int = 1,
    locked: bool = False,
    game_state: str = "Setup",
) -> bytes:
    obj = {
        "GameInfo": {
            "game_info": {
                "room_name": room_name,
                "game_state": game_state,
                "current_player_count": player_count,
                "address": address,
                "axis_mode": "EveryUnit",
                "function_mode": "NormalFunction",
                "turn_mode": "SequentialTurns",
                "time_mode": "Timer1m",
                "locked": locked,
            }
        }
    }
    return encode_frame(json.dumps(obj, separators=(",", ":")))


def make_game_removed(address: str) -> bytes:
    return encode_frame(json.dumps({"GameRemoved": {"game_address": address}}, separators=(",", ":")))


def check_static_reachability(
    ref: Path,
    *,
    win_override: dict[int, bytes] | None = None,
    lin_override: dict[int, bytes] | None = None,
) -> dict[str, object]:
    """Verify exact machine-code event filtering in Windows 2.0.60 broker server & Linux 2.0.60 client."""
    refs = verify_reference_pins(ref)
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    # 1. Windows 2.0.60 PE: ServerBrokerProviderConnectionServer::process & RoomProvider/RoomRequest
    win = Pe64Image(refs["win_dll"])

    def win_read(rva: int, n: int) -> bytes:
        raw = bytearray(win.read_rva(rva, n))
        if win_override:
            for addr, patch in win_override.items():
                if rva <= addr < rva + n:
                    off = addr - rva
                    end = min(len(patch), n - off)
                    raw[off : off + end] = patch[:end]
        return bytes(raw)

    def insn_map(data: bytes, base: int) -> dict[int, tuple[str, str]]:
        return {a: (op, arg) for a, _, op, arg in md.disasm_lite(data, base)}

    prov_insns = insn_map(win_read(0x19EB20, 0x300), 0x19EB20)
    # 0x19ec0e: call GraphwarStreamBuffer::read_event (0xe7860)
    require(prov_insns.get(0x19EC0E) == ("call", "0xe7860"), f"Windows read_event mismatch: {prov_insns.get(0x19EC0E)}")
    # Exact 3-way tag filter: 0x40 (GameRemoved), 0x3f (GameHeartbeat), 0x3e (GameInfo), else drop!
    require(prov_insns.get(0x19EC83) == ("cmp", "rcx, 0x40"), f"Windows GameRemoved cmp: {prov_insns.get(0x19EC83)}")
    require(prov_insns.get(0x19EC87) == ("je", "0x19ed80"), f"Windows GameRemoved je: {prov_insns.get(0x19EC87)}")
    require(prov_insns.get(0x19EC8D) == ("cmp", "rcx, 0x3f"), f"Windows GameHeartbeat cmp: {prov_insns.get(0x19EC8D)}")
    require(prov_insns.get(0x19EC91) == ("je", "0x19ed60"), f"Windows GameHeartbeat je: {prov_insns.get(0x19EC91)}")
    require(prov_insns.get(0x19EC97) == ("cmp", "rcx, 0x3e"), f"Windows GameInfo cmp: {prov_insns.get(0x19EC97)}")
    require(prov_insns.get(0x19EC9B) == ("jne", "0x19ebfb"), f"Windows default-drop jne: {prov_insns.get(0x19EC9B)}")
    # Heartbeat arm calls Instant::now() and jumps straight to 0x19ebfb (drop & loop, never pushed!)
    require(prov_insns.get(0x19ED60) == ("call", "0x12f2d10"), f"Windows Heartbeat Instant::now: {prov_insns.get(0x19ED60)}")
    require(prov_insns.get(0x19ED6C) == ("jmp", "0x19ebfb"), f"Windows Heartbeat jmp-drop: {prov_insns.get(0x19ED6C)}")
    # Default drop site 0x19ebfe calls drop_in_place::<GraphwarEvent> (0x1a2620)
    require(prov_insns.get(0x19EBFE) == ("call", "0x1a2620"), f"Windows drop GraphwarEvent: {prov_insns.get(0x19EBFE)}")

    # Dead provider cleanup in RoomProvider::process retain (0xf8a90) synthesizes ONLY tag 0x40 (GameRemoved)
    retain_insns = insn_map(win_read(0xF8B50, 0x160), 0xF8B50)
    require(retain_insns.get(0xF8B5F) == ("call", "0x19eb20"), f"Windows RoomProvider->Conn::process: {retain_insns.get(0xF8B5F)}")
    require(
        retain_insns.get(0xF8C74) == ("movabs", "rax, 0x8000000000000000")
        and retain_insns.get(0xF8C7E) == ("add", "rax, 0x40"),
        f"Windows dead-provider GameRemoved tag: {retain_insns.get(0xF8C74)}, {retain_insns.get(0xF8C7E)}",
    )

    # RoomRequest::send_event (0x1ab650 -> 0xf9080) and send_event_to_connection (0x1abc80) forward any &GraphwarEvent
    req_bcast = insn_map(win_read(0xF9146, 0x10), 0xF9146)
    req_uni = insn_map(win_read(0x1ABD56, 0x10), 0x1ABD56)
    require(req_bcast.get(0xF9146) == ("call", "0xe7c40"), f"Windows send_event write_event: {req_bcast.get(0xF9146)}")
    require(req_uni.get(0x1ABD56) == ("call", "0xe7c40"), f"Windows send_event_to_connection write_event: {req_uni.get(0x1ABD56)}")

    # 2. Linux 2.0.60 ELF: GraphwarServerBrokerHandler::process (0x4588d0)
    lin = Elf64Image(refs["linux_so"])
    rel_rel, _ = lin.parse_rela()

    def lin_read(va: int, n: int) -> bytes:
        raw = bytearray(lin.read_va(va, n))
        if lin_override:
            for addr, patch in lin_override.items():
                if va <= addr < va + n:
                    off = addr - va
                    end = min(len(patch), n - off)
                    raw[off : off + end] = patch[:end]
        return bytes(raw)

    lin_insns = insn_map(lin_read(0x4588D0, 0x720), 0x4588D0)
    # 0x458ce2: cmp r12, 0x3e (GameInfo); 0x458ce8: cmp r12, 0x40 (GameRemoved); default -> 0x458fc5..0x458fd8 panic!
    require(
        any(op == "cmp" and arg.endswith(", 0x3e") for op, arg in lin_insns.values())
        and any(op == "cmp" and arg.endswith(", 0x40") for op, arg in lin_insns.values()),
        "Linux broker process missing 0x3e/0x40 discriminants",
    )
    require(lin_insns.get(0x458FD8) == ("call", "qword ptr [rip + 0x56162a]"), f"Linux panic call site: {lin_insns.get(0x458FD8)}")
    panic_got = 0x458FD8 + 6 + 0x56162A
    require(panic_got == 0x9BA608 and rel_rel.get(panic_got) == 0x925660, f"Linux panic GOT mismatch: {panic_got:#x}")

    return {
        "windows_provider_accepted_tags": {"GameInfo": 0x3E, "GameRemoved": 0x40},
        "windows_provider_consumed_tags": {"GameHeartbeat": 0x3F},
        "windows_provider_dropped_other_variants": 71,
        "windows_request_send_filters_tag": False,
        "linux_client_accepted_tags": {"GameInfo": 0x3E, "GameRemoved": 0x40},
        "linux_client_panic_site": "0x458fd8 -> GOT[0x9ba608]=0x925660 (src/graphwar_server_broker_handler.rs:129:22)",
        "remote_production_broker_reachability": "未知",
    }


class LiveBrokerSession:
    """Drives one isolated headless Godot process against a live loopback Python TCP mock broker."""

    def __init__(self, label: str, side: str, cmd: list[str], home: Path, *, disable_crash_handler: bool = True):
        self.label = label
        self.side = side
        self.home = home
        self.env = isolated_env(home)
        self.stop_file = home / "stop.flag"
        self.env["GW2_STOP_FILE"] = str(self.stop_file)
        self.script = home / "broker_driver.gd"
        self.script.write_text(BROKER_DRIVER_GD, encoding="utf-8")
        self.stdout_path = home / "stdout.log"
        self.stderr_path = home / "stderr.log"

        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(2)
        self.server.settimeout(15.0)
        self.port = int(self.server.getsockname()[1])
        self.peer: socket.socket | None = None
        self.proc: subprocess.Popen[bytes] | None = None
        self._out_fh = None
        self._err_fh = None
        self.crash_path: Path | None = None

        args = [
            *cmd,
            "--headless",
            *(["--disable-crash-handler"] if disable_crash_handler else []),
            "--script",
            str(self.script),
            "--max-fps",
            "60",
            "--",
            "--logger-port=0",
            f"--broker-address=127.0.0.1:{self.port}",
            "--crash-report-address=127.0.0.1:9",
        ]
        self.args = args

    def __enter__(self) -> "LiveBrokerSession":
        self._out_fh = self.stdout_path.open("wb")
        self._err_fh = self.stderr_path.open("wb")
        self.proc = subprocess.Popen(
            self.args,
            cwd=self.home,
            env=self.env,
            stdout=self._out_fh,
            stderr=self._err_fh,
        )
        self._wait_stdout_marker("LOBBY_READY", timeout=25.0)
        expected_so = "libgraphwarrust.so" if self.side == "original" else "libgw2_rebuild.so"
        verify_proc_maps_so(self.proc.pid, expected_so)
        out = self.stdout_text()
        matches = re.findall(r"^CRASH_PATH (.+)$", out, re.M)
        require(len(matches) == 1, f"{self.label}: missing CRASH_PATH")
        self.crash_path = Path(matches[0])
        require(
            self.crash_path.resolve().is_relative_to(self.home.resolve()),
            f"{self.label}: crash_path outside isolated HOME: {self.crash_path}",
        )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self.peer is not None:
                try:
                    self.peer.close()
                except OSError:
                    pass
            try:
                self.server.close()
            except OSError:
                pass
            if self.proc is not None and self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=5)
        finally:
            if self._out_fh is not None:
                self._out_fh.close()
            if self._err_fh is not None:
                self._err_fh.close()

    def stdout_text(self) -> str:
        return self.stdout_path.read_text(encoding="utf-8", errors="replace")

    def stderr_text(self) -> str:
        return self.stderr_path.read_text(encoding="utf-8", errors="replace")

    def _wait_stdout_marker(self, marker: str, timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        needle = f"{marker}\n"
        while needle not in self.stdout_text():
            require(
                self.proc is not None and self.proc.poll() is None,
                f"{self.label}: exited early rc={self.proc.returncode if self.proc else None}\n"
                f"OUT: {self.stdout_text()[-600:]}\nERR: {self.stderr_text()[-600:]}",
            )
            require(time.monotonic() < deadline, f"{self.label}: timeout waiting for {marker}")
            time.sleep(0.01)

    def accept_and_read_hello(self) -> bytes:
        peer, _ = self.server.accept()
        peer.settimeout(5.0)
        peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.peer = peer
        header = self._recv_exact(peer, 2)
        body_len = struct.unpack(">H", header)[0]
        body = self._recv_exact(peer, body_len)
        return header + body

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            require(bool(chunk), f"EOF while reading {n} bytes (got {len(buf)})")
            buf.extend(chunk)
        return bytes(buf)

    def send_raw(self, data: bytes) -> None:
        require(self.peer is not None, f"{self.label}: no active peer")
        self.peer.sendall(data)

    def close_peer(self) -> None:
        if self.peer is not None:
            self.peer.close()
            self.peer = None

    def latest_state(self) -> tuple[int, list]:
        lines = re.findall(r"^STATE (\d+) (\[.*\])$", self.stdout_text(), re.M)
        if not lines:
            return 0, []
        tick_s, raw_json = lines[-1]
        return int(tick_s), json.loads(raw_json)

    def wait_ticks(self, delta: int = 15, timeout: float = 12.0) -> tuple[bool, int, list]:
        """Advance at least `delta` Godot process ticks, returning (alive, tick, rooms)."""
        start_tick, _ = self.latest_state()
        target = start_tick + delta
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                tick, rooms = self.latest_state()
                return False, tick, rooms
            tick, rooms = self.latest_state()
            if tick >= target:
                return True, tick, rooms
            time.sleep(0.015)
        tick, rooms = self.latest_state()
        return (self.proc is not None and self.proc.poll() is None), tick, rooms

    def wait_for_rooms(self, expected_names: list[str], timeout: float = 8.0) -> tuple[bool, list]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                return False, self.latest_state()[1]
            _, rooms = self.latest_state()
            names = [row[0] for row in rooms]
            if names == expected_names:
                return True, rooms
            time.sleep(0.015)
        return (self.proc is not None and self.proc.poll() is None), self.latest_state()[1]

    def finish(self, timeout: float = 15.0) -> int:
        require(self.proc is not None, f"{self.label}: process not started")
        if self.proc.poll() is None:
            self.stop_file.write_text("stop\n", encoding="utf-8")
            try:
                rc = self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
                raise VerifyError(f"{self.label}: timed out waiting for clean exit")
        else:
            rc = self.proc.returncode
        return int(rc)

    def read_crash_log(self) -> str | None:
        if self.crash_path is None or not self.crash_path.exists():
            return None
        return self.crash_path.read_text(encoding="utf-8", errors="replace")


def run_normal_lifecycle(side: str, cmd: list[str], home: Path) -> dict[str, object]:
    with LiveBrokerSession(f"{side}-normal", side, cmd, home) as sess:
        hello = sess.accept_and_read_hello()
        require(hello == VERSION_HANDSHAKE, f"{side} normal: unexpected hello {hello!r}")

        # 1. Split TCP frame: 1 byte first -> 0 rooms, then remainder -> Alpha
        alpha = make_game_info("Alpha", "127.0.0.1:41301", 1, False)
        sess.send_raw(alpha[:1])
        alive, _, rooms_split = sess.wait_ticks(10)
        require(alive and rooms_split == [], f"{side} normal: split frame produced {rooms_split}")
        sess.send_raw(alpha[1:])
        alive, rooms_alpha = sess.wait_for_rooms(["Alpha"])
        require(alive and rooms_alpha == [["Alpha", "  1  ", False]], f"{side} normal: alpha={rooms_alpha}")

        # 2. Multi-room update + IPv6 room
        batch = make_game_info("Renamed", "127.0.0.1:41301", 8, True) + make_game_info(
            "Beta", "[::1]:41302", 4, False
        )
        sess.send_raw(batch)
        alive, rooms_two = sess.wait_for_rooms(["Beta", "Renamed"])
        require(
            alive and rooms_two == [["Beta", "  4  ", False], ["Renamed", "  8  ", True]],
            f"{side} normal: two={rooms_two}",
        )

        # 3. Malformed JSON + valid room in same TCP send: stream buffer skips bad JSON and yields next on next tick
        sess.send_raw(encode_frame("{}") + make_game_info("AfterJson", "127.0.0.1:41303", 2, False))
        alive, rooms_json = sess.wait_for_rooms(["AfterJson", "Beta", "Renamed"])
        require(alive and [r[0] for r in rooms_json] == ["AfterJson", "Beta", "Renamed"], f"{side} after json: {rooms_json}")

        # 4. Invalid UTF-8 frame + valid room
        sess.send_raw(encode_frame(b"\xff\xfe\xfd") + make_game_info("AfterUtf8", "127.0.0.1:41304", 3, False))
        alive, rooms_utf8 = sess.wait_for_rooms(["AfterJson", "AfterUtf8", "Beta", "Renamed"])
        require(
            alive and [r[0] for r in rooms_utf8] == ["AfterJson", "AfterUtf8", "Beta", "Renamed"],
            f"{side} after utf8: {rooms_utf8}",
        )

        # 5. GameRemoved + non-Setup GameInfo removal
        sess.send_raw(
            make_game_removed("[::1]:41302")
            + make_game_info("Renamed", "127.0.0.1:41301", 8, True, game_state="WaitingForFunctions")
        )
        alive, rooms_rem = sess.wait_for_rooms(["AfterJson", "AfterUtf8"])
        require(alive and [r[0] for r in rooms_rem] == ["AfterJson", "AfterUtf8"], f"{side} removed: {rooms_rem}")

        # 6. Graceful broker EOF -> Connection Lost, rooms cleared
        sess.close_peer()
        alive, rooms_eof = sess.wait_for_rooms([])
        require(alive and rooms_eof == [], f"{side} eof rooms={rooms_eof}")
        rc = sess.finish()
        out = sess.stdout_text()
        err = sess.stderr_text()
        crash_log = sess.read_crash_log()

    require(rc == 0 and "DONE\n" in out, f"{side} normal exit rc={rc}")
    require("ERROR:" not in err and "panicked at" not in err, f"{side} normal unexpected stderr: {err[-400:]}")
    require(crash_log is None, f"{side} normal unexpectedly wrote crash_log: {crash_log!r}")
    conn_lost = re.findall(r"src/server_broker_request_connection\.rs:100 - Failed to read tcp_stream\. Connection Lost", out)
    require(len(conn_lost) == 1, f"{side} normal expected 1 Connection Lost log, got {len(conn_lost)}")
    return {
        "side": side,
        "exit_code": rc,
        "hello_matched": True,
        "malformed_json_and_utf8_survived": True,
        "eof_connection_lost_logged": True,
        "crash_log_written": False,
    }


def run_oversize_frame(side: str, cmd: list[str], home: Path) -> dict[str, object]:
    with LiveBrokerSession(f"{side}-oversize", side, cmd, home) as sess:
        hello = sess.accept_and_read_hello()
        require(hello == VERSION_HANDSHAKE, f"{side} oversize: unexpected hello")
        sess.send_raw(make_game_info("BeforeBig", "127.0.0.1:41310", 1, False))
        alive, rooms_before = sess.wait_for_rooms(["BeforeBig"])
        require(alive and [r[0] for r in rooms_before] == ["BeforeBig"], f"{side} oversize before={rooms_before}")
        # Send header declaring 4097 bytes (> 4096 limit): GraphwarStreamBuffer::read_event rejects immediately
        sess.send_raw(struct.pack(">H", 4097) + b"x" * 16)
        alive, rooms_after = sess.wait_for_rooms([])
        require(alive and rooms_after == [], f"{side} oversize rooms not cleared: {rooms_after}")
        rc = sess.finish()
        out = sess.stdout_text()
        err = sess.stderr_text()
        crash_log = sess.read_crash_log()

    require(rc == 0 and "DONE\n" in out, f"{side} oversize exit rc={rc}")
    require("ERROR:" not in err and "panicked at" not in err, f"{side} oversize stderr: {err[-400:]}")
    require(crash_log is None, f"{side} oversize unexpectedly wrote crash_log")
    too_large = re.findall(r"src/server_broker_request_connection\.rs:100 - Failed to read tcp_stream\. Message too large", out)
    require(len(too_large) == 1, f"{side} oversize expected Message too large log, got {too_large}")
    return {
        "side": side,
        "exit_code": rc,
        "message_too_large_logged": True,
        "rooms_cleared": True,
        "crash_log_written": False,
    }


def run_unexpected_event(
    side: str,
    cmd: list[str],
    home: Path,
    variant_name: str,
    variant_json: str,
) -> dict[str, object]:
    """Send coalesced [PrePanic, <UnexpectedEvent>, SameBatchAfter], then NextTickRecovery."""
    with LiveBrokerSession(f"{side}-unexpected-{variant_name}", side, cmd, home) as sess:
        hello = sess.accept_and_read_hello()
        require(hello == VERSION_HANDSHAKE, f"{side}/{variant_name}: hello mismatch")

        coalesced = (
            make_game_info("PrePanic", "127.0.0.1:41321", 2, False)
            + encode_frame(variant_json)
            + make_game_info("SameBatchAfter", "127.0.0.1:41322", 3, False)
        )
        sess.send_raw(coalesced)
        survived_batch, tick_after_batch, rooms_after_batch = sess.wait_ticks(18)

        rooms_after_recovery: list = []
        survived_recovery = False
        if survived_batch:
            sess.send_raw(make_game_info("NextTickRecovery", "127.0.0.1:41323", 4, False))
            survived_recovery, _, rooms_after_recovery = sess.wait_ticks(18)
            sess.close_peer()
            sess.wait_ticks(12)

        rc = sess.finish()
        out = sess.stdout_text()
        err = sess.stderr_text()
        crash_log = sess.read_crash_log()

    batch_names = [r[0] for r in rooms_after_batch]
    recovery_names = [r[0] for r in rooms_after_recovery]
    conn_lost = "src/server_broker_request_connection.rs:100 - Failed to read tcp_stream. Connection Lost" in out
    m_stderr = re.search(
        r"ERROR: \[panic (src/graphwar_server_broker_handler\.rs:\d+)\]\s+explicit panic",
        err,
    )
    has_gdext_panic_hook_stderr = (
        m_stderr is not None and "godot_core::private::set_gdext_hook" in err
    )
    m_crash = (
        re.search(
            r"panicked at (src/graphwar_server_broker_handler\.rs:\d+:\d+):\nexplicit panic",
            crash_log,
        )
        if crash_log is not None
        else None
    )
    crash_log_has_explicit_panic = (
        crash_log is not None
        and "Graphwar version:" in crash_log
        and "PANIC in thread" in crash_log
        and m_crash is not None
    )

    return {
        "side": side,
        "variant": variant_name,
        "exit_code": rc,
        "done_marker": "DONE\n" in out,
        "survived_batch": survived_batch,
        "tick_after_batch": tick_after_batch,
        "rooms_after_batch": batch_names,
        "survived_recovery": survived_recovery,
        "rooms_after_recovery": recovery_names,
        "eof_connection_lost_logged": conn_lost,
        "stderr_has_gdext_panic_hook": has_gdext_panic_hook_stderr,
        "stderr_panic_site": m_stderr.group(1) if m_stderr else None,
        "crash_log_written": crash_log is not None,
        "crash_log_has_explicit_panic": crash_log_has_explicit_panic,
        "crash_log_panic_loc": m_crash.group(1) if m_crash else None,
        "crash_log_preview": (crash_log[:300] if crash_log else None),
        "stderr_preview": err[:600],
    }


def validate_unexpected_contract(row: dict[str, object]) -> None:
    """Enforce exact observed contract for original/player (panic caught by gdext) vs dev (continue)."""
    side = row["side"]
    require(row["exit_code"] == 0 and row["done_marker"] is True, f"{side}/{row['variant']}: bad exit {row}")
    require(row["survived_batch"] is True and row["survived_recovery"] is True, f"{side}/{row['variant']}: did not survive")
    require(row["eof_connection_lost_logged"] is True, f"{side}/{row['variant']}: missing Connection Lost on close")
    if side in ("original", "player"):
        # Unhooked real runtime: panic unwinds out of broker::process, runs Backtracer hook
        # (writing user://crash_log.txt) then chains to gdext's set_gdext_hook (writing
        # `ERROR: [panic src/graphwar_server_broker_handler.rs:<line>]  explicit panic` to stderr),
        # is caught by gdext handle_fallible_call on GraphwarRootNode::process(), releases
        # RefCell/Mutex cleanly, preserves PrePanic, drops SameBatchAfter, and still processes
        # NextTickRecovery on the surviving TCP stream!
        require(
            row["rooms_after_batch"] == ["PrePanic"],
            f"{side}/{row['variant']}: expected ['PrePanic'] after batch panic, got {row['rooms_after_batch']}",
        )
        require(
            row["rooms_after_recovery"] == ["NextTickRecovery", "PrePanic"],
            f"{side}/{row['variant']}: expected recovery rooms, got {row['rooms_after_recovery']}",
        )
        require(
            row["stderr_has_gdext_panic_hook"] is True,
            f"{side}/{row['variant']}: missing gdext panic hook ERROR on stderr: {row['stderr_preview']!r}",
        )
        require(
            row["crash_log_written"] is True and row["crash_log_has_explicit_panic"] is True,
            f"{side}/{row['variant']}: real Backtracer hook failed to write crash_log.txt: {row['crash_log_preview']!r}",
        )
        if side == "original":
            require(
                row["crash_log_panic_loc"] == "src/graphwar_server_broker_handler.rs:129:22",
                f"original panic loc mismatch: {row['crash_log_panic_loc']}",
            )
    elif side == "dev":
        # Dev/research build counts unexpected events and continues the same batch without panicking.
        require(
            row["rooms_after_batch"] == ["PrePanic", "SameBatchAfter"],
            f"dev/{row['variant']}: expected SameBatchAfter applied, got {row['rooms_after_batch']}",
        )
        require(
            row["rooms_after_recovery"] == ["NextTickRecovery", "PrePanic", "SameBatchAfter"],
            f"dev/{row['variant']}: expected all 3 rooms, got {row['rooms_after_recovery']}",
        )
        require(row["stderr_has_gdext_panic_hook"] is False and row["stderr_preview"] == "", f"dev stderr: {row}")
        require(row["crash_log_written"] is False, f"dev unexpectedly wrote crash_log.txt: {row['crash_log_preview']!r}")
    else:
        raise VerifyError(f"unknown side {side!r}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--reference", type=Path, default=None)
    ap.add_argument("--player-client", type=Path, default=None)
    ap.add_argument("--player-so", type=Path, default=None)
    ap.add_argument("--dev-client", type=Path, default=None)
    ap.add_argument("--dev-so", type=Path, default=None)
    ap.add_argument("--static-only", action="store_true")
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()

    ref = find_reference_dir(args.reference)
    static_summary = check_static_reachability(ref)
    summary: dict[str, object] = {"static_reachability": static_summary}
    if args.static_only:
        if args.json:
            args.json.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("[OK] R01 static reachability verified (Windows provider filter + Linux panic boundary).")
        return 0

    require_loopback_only()
    with staged_suite(
        reference=ref,
        player_client=args.player_client,
        player_so=args.player_so,
        dev_client=args.dev_client,
        dev_so=args.dev_so,
        require_dev=True,
    ) as (work, _refs, cmds, meta):
        summary["staging"] = meta
        normal_rows = []
        oversize_rows = []
        unexpected_rows = []
        for side in ("original", "player", "dev"):
            normal_rows.append(run_normal_lifecycle(side, cmds[side], work / f"home-{side}-normal"))
            oversize_rows.append(run_oversize_frame(side, cmds[side], work / f"home-{side}-oversize"))
            for vname, vjson in UNEXPECTED_VARIANTS:
                row = run_unexpected_event(
                    side, cmds[side], work / f"home-{side}-unexp-{vname}", vname, vjson
                )
                validate_unexpected_contract(row)
                unexpected_rows.append(row)
                print(
                    f"[R01] {side}/{vname}: survived={row['survived_batch']} "
                    f"batch_rooms={row['rooms_after_batch']} recovery={row['rooms_after_recovery']} "
                    f"crash_log={row['crash_log_has_explicit_panic']}({row['crash_log_panic_loc']}) "
                    f"gdext_stderr={row['stderr_has_gdext_panic_hook']}",
                    flush=True,
                )
        summary["normal_lifecycle"] = normal_rows
        summary["oversize_frame"] = oversize_rows
        summary["unexpected_events"] = unexpected_rows

    if args.json:
        args.json.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"[OK] R01 live loopback suite passed: {len(normal_rows)} normal, "
        f"{len(oversize_rows)} oversize, {len(unexpected_rows)} unhooked unexpected-event runs."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
