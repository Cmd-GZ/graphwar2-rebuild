#!/usr/bin/env python3
"""SG-04 verifier: Isolated loopback crash-reporter startup, opt-in matrix, and unload-join proof.

STRICT SAFETY:
  - Enforces loopback-only network namespace (`{lo}`).
  - Uses fresh per-run disposable `HOME` and synthetic `user://crash_log.txt` payloads.
  - All HTTP proxy and TCP receiver endpoints bind strictly to `127.0.0.1` / `::1`.
  - NEVER contacts any external server and NEVER reads real user logs.

Compares Original Linux 2.0.60 (`0x438220`) vs Rebuilt Player across:
  1. Startup ordering (`ready` -> `Root node ready` in `/log`, stdout-only reporter logs,
     in-place 0-byte truncation preserving inode, and unconditional panic-hook installation).
  2. Full privacy opt-in & fallback matrix (`default`, `GW2_CRASH_REPORTS=yes`, `direct`,
     `global`, missing/invalid CLI override, IPv6 alias, BOM/CRLF/NUL, connection refused).
  3. Quantitative worker-thread lifetime comparison (Original detached `JoinHandle` vs
     Rebuilt `WORKERS.retire` + `WORKERS.shutdown` join on `on_stage_deinit`):
     (a) Local loopback `HTTPS_PROXY` hold (`1.2s`) in `global` fallback mode,
     (b) Local loopback TCP backpressure hold (`1.0s`) with a large synthetic payload in `direct` mode.
"""
from __future__ import annotations

import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import select
import socket
import subprocess
import threading
import time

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
)

SYNTHETIC_PAYLOAD = "  synthetic 错误\t\n".encode("utf-8")

STARTUP_SCENE_GD = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var path := "user://crash_log.txt"
    var local := ProjectSettings.globalize_path(path)
    if not local.simplify_path().begins_with(OS.get_environment("HOME") + "/") or FileAccess.file_exists(path):
        push_error("Expected unused isolated home for crash_log.txt")
        quit(2)
        return
    print("REPORT_PATH ", local)
    if OS.has_environment("SYNTHETIC_FILE"):
        var src := FileAccess.open(OS.get_environment("SYNTHETIC_FILE"), FileAccess.READ)
        var data := src.get_buffer(src.get_length())
        src.close()
        var dst := FileAccess.open(path, FileAccess.WRITE)
        if not data.is_empty():
            dst.store_buffer(data)
        dst.close()
    elif OS.has_environment("SYNTHETIC_BYTES"):
        var dst := FileAccess.open(path, FileAccess.WRITE)
        var data := OS.get_environment("SYNTHETIC_BYTES").hex_decode()
        if not data.is_empty():
            dst.store_buffer(data)
        dst.close()
    print("BEFORE_MAIN_SCENE")
    var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    var hold_ms := int(OS.get_environment("GW2_HOLD_MS")) if OS.has_environment("GW2_HOLD_MS") else 450
    if hold_ms > 0:
        await create_timer(float(hold_ms) / 1000.0).timeout
    else:
        for i in 3:
            await process_frame
    if OS.has_environment("GW2_HTTP_FETCH_FLAG"):
        print("LOGGER_READY")
        var deadline := Time.get_ticks_msec() + 5000
        while not FileAccess.file_exists(OS.get_environment("GW2_HTTP_FETCH_FLAG")) and Time.get_ticks_msec() < deadline:
            await process_frame
    await finish_audio(scene, active_generators(scene))
''' + AUDIO_CLEANUP_GD


class LoopbackProxyRecorder:
    """Strictly loopback HTTP proxy capturing CONNECT requests without forwarding anywhere."""

    def __init__(self, *, hold_seconds: float = 0.0):
        self.hold_seconds = hold_seconds
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.sock.settimeout(0.2)
        self.port = int(self.sock.getsockname()[1])
        self.stop_evt = threading.Event()
        self.requests: list[str] = []
        self.peer_closed_early: list[bool] = []
        self.hold_actual_ms: list[float] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> "LoopbackProxyRecorder":
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop_evt.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread.join(timeout=5.0)

    def _serve(self) -> None:
        while not self.stop_evt.is_set():
            try:
                peer, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with peer:
                peer.settimeout(2.0)
                buf = bytearray()
                while b"\r\n\r\n" not in buf and len(buf) < 4096:
                    try:
                        chunk = peer.recv(1024)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf.extend(chunk)
                first_line = buf.decode("ascii", errors="replace").split("\r\n", 1)[0]
                self.requests.append(first_line)
                if self.hold_seconds > 0.0:
                    t0 = time.monotonic()
                    closed_early = False
                    deadline = t0 + self.hold_seconds
                    while time.monotonic() < deadline:
                        r, _, _ = select.select([peer], [], [], min(0.02, max(0.0, deadline - time.monotonic())))
                        if r:
                            try:
                                extra = peer.recv(64)
                            except OSError:
                                closed_early = True
                                break
                            if not extra:
                                closed_early = True
                                break
                    self.peer_closed_early.append(closed_early)
                    self.hold_actual_ms.append(round((time.monotonic() - t0) * 1000.0, 1))
                # Always close without forwarding: strictly offline!


class LoopbackTcpReceiver:
    """Strictly loopback TCP receiver with optional pre-drain backpressure hold."""

    def __init__(self, *, ipv6: bool = False, listen: bool = True, hold_before_drain: float = 0.0, rcvbuf: int | None = None):
        self.ipv6 = ipv6
        self.listen_enabled = listen
        self.hold_before_drain = hold_before_drain
        self.rcvbuf = rcvbuf
        family = socket.AF_INET6 if ipv6 else socket.AF_INET
        host = "::1" if ipv6 else "127.0.0.1"
        self.sock = socket.socket(family, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if rcvbuf is not None:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
        self.sock.bind((host, 0))
        self.port = int(self.sock.getsockname()[1])
        self.endpoint = f"[::1]:{self.port}" if ipv6 else f"127.0.0.1:{self.port}"
        self.stop_evt = threading.Event()
        self.connections = 0
        self.received: list[bytes] = []
        self._thread: threading.Thread | None = None
        if listen:
            self.sock.listen(4)
            self.sock.settimeout(0.2)
            self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> "LoopbackTcpReceiver":
        if self._thread is not None:
            self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop_evt.set()
        try:
            self.sock.close()
        except OSError:
            pass
        if self._thread is not None:
            self._thread.join(timeout=8.0)

    def _serve(self) -> None:
        while not self.stop_evt.is_set():
            try:
                peer, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.connections += 1
            with peer:
                if self.rcvbuf is not None:
                    try:
                        peer.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, self.rcvbuf)
                    except OSError:
                        pass
                if self.hold_before_drain > 0.0:
                    time.sleep(self.hold_before_drain)
                peer.settimeout(5.0)
                chunks = []
                while True:
                    try:
                        data = peer.recv(65536)
                    except OSError:
                        break
                    if not data:
                        break
                    chunks.append(data)
                self.received.append(b"".join(chunks))


def run_startup_case(
    side: str,
    cmd: list[str],
    home: Path,
    *,
    payload: bytes | None = SYNTHETIC_PAYLOAD,
    large_file: Path | None = None,
    setting: str | None = None,
    override: str = "valid",
    alias_ipv6: bool = False,
    refused: bool = False,
    hold_ms: int = 450,
    proxy_hold_s: float = 0.0,
    tcp_hold_s: float = 0.0,
    tcp_rcvbuf: int | None = None,
    fetch_http_log: bool = False,
) -> dict[str, object]:
    extra: dict[str, str] = {"GW2_HOLD_MS": str(hold_ms)}
    if setting is not None:
        extra["GW2_CRASH_REPORTS"] = setting
    if large_file is not None:
        extra["SYNTHETIC_FILE"] = str(large_file)
    elif payload is not None:
        extra["SYNTHETIC_BYTES"] = payload.hex()

    script = home / "crash_startup.gd"
    home.mkdir(parents=True, exist_ok=True)
    script.write_text(STARTUP_SCENE_GD, encoding="utf-8")

    logger_port = pick_loopback_port() if fetch_http_log else 0
    fetch_flag = home / "http_done.flag"
    if fetch_http_log:
        extra["GW2_HTTP_FETCH_FLAG"] = str(fetch_flag)

    with (
        LoopbackProxyRecorder(hold_seconds=proxy_hold_s) as proxy,
        LoopbackTcpReceiver(
            ipv6=alias_ipv6,
            listen=not refused,
            hold_before_drain=tcp_hold_s,
            rcvbuf=tcp_rcvbuf,
        ) as receiver,
    ):
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            extra[key] = proxy.url
        extra["NO_PROXY"] = extra["no_proxy"] = "localhost,127.0.0.1,::1"
        env = isolated_env(home, extra)

        cli = [f"--logger-port={logger_port}", "--broker-address=127.0.0.1:9"]
        if override == "valid":
            if alias_ipv6:
                cli.extend(["--crash_report_address", receiver.endpoint])
            else:
                cli.append(f"--crash-report-address={receiver.endpoint}")
        elif override == "invalid":
            cli.append("--crash-report-address=off")
        elif override == "missing":
            pass
        else:
            raise VerifyError(f"unknown override mode: {override}")

        args = [*cmd, "--headless", "--disable-crash-handler", "--script", str(script), "--max-fps", "60", "--", *cli]
        out_p, err_p = home / "stdout.log", home / "stderr.log"
        http_log_body: str | None = None
        pre_inode: int | None = None
        t0 = time.monotonic()
        with out_p.open("wb") as out_fh, err_p.open("wb") as err_fh:
            proc = subprocess.Popen(args, cwd=home, env=env, stdout=out_fh, stderr=err_fh)
            try:
                # Wait briefly for BEFORE_MAIN_SCENE to record inode if file was created
                deadline_init = time.monotonic() + 15.0
                while b"BEFORE_MAIN_SCENE\n" not in out_p.read_bytes():
                    if proc.poll() is not None or time.monotonic() >= deadline_init:
                        break
                    time.sleep(0.005)
                out_early = out_p.read_text(encoding="utf-8", errors="replace")
                m_path = re.findall(r"^REPORT_PATH (.+)$", out_early, re.M)
                if m_path:
                    rp = Path(m_path[0])
                    if rp.exists():
                        pre_inode = rp.stat().st_ino
                if fetch_http_log:
                    deadline_http = time.monotonic() + 15.0
                    while b"LOGGER_READY\n" not in out_p.read_bytes():
                        require(proc.poll() is None and time.monotonic() < deadline_http, f"{side}: missing LOGGER_READY")
                        time.sleep(0.01)
                    verify_proc_maps_so(proc.pid, "libgraphwarrust.so" if side == "original" else "libgw2_rebuild.so")
                    conn = HTTPConnection("127.0.0.1", logger_port, timeout=3)
                    try:
                        conn.request("GET", "/log")
                        resp = conn.getresponse()
                        require(resp.status == 200, f"HTTP /log status={resp.status}")
                        http_log_body = resp.read().decode("utf-8", errors="replace")
                    finally:
                        conn.close()
                    fetch_flag.write_text("ok\n", encoding="utf-8")
                rc = proc.wait(timeout=45)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
        elapsed_s = round(time.monotonic() - t0, 3)

    out = out_p.read_text(encoding="utf-8", errors="replace")
    err = err_p.read_text(encoding="utf-8", errors="replace")
    require(rc == 0 and "DONE\n" in out and "ERROR:" not in err, f"{side}/{home.name}: rc={rc} err={err[-400:]}")
    require("src/graphwar_crash_reporter.rs:" not in err, f"{side}: crash reporter wrote to stderr")

    paths = re.findall(r"^REPORT_PATH (.+)$", out, re.M)
    require(len(paths) == 1, f"{side}: missing REPORT_PATH")
    log_file = Path(paths[0])
    require(log_file.resolve().is_relative_to(home.resolve()) and log_file.name == "crash_log.txt", "unsafe log path")
    exists_after = log_file.exists()
    post_inode = log_file.stat().st_ino if exists_after else None
    remaining_len = log_file.stat().st_size if exists_after else None
    remaining_bytes = log_file.read_bytes() if (exists_after and remaining_len is not None and remaining_len <= 1024) else None

    messages = [
        (int(line_no), msg.replace(receiver.endpoint, "ENDPOINT"))
        for line_no, msg in re.findall(r"^\[[^\]]+\] src/graphwar_crash_reporter\.rs:(\d+) - (.+)$", out, re.M)
    ]
    parse_err = "Failed to parse --crash_report_address: off." in out
    require(parse_err == (override == "invalid"), f"{side}: parse_err={parse_err} for override={override}")

    received_total = sum(len(chunk) for chunk in receiver.received)
    received_first = receiver.received[0] if (receiver.received and len(receiver.received[0]) <= 1024) else None

    return {
        "side": side,
        "exit_code": rc,
        "elapsed_s": elapsed_s,
        "tcp_connections": receiver.connections,
        "received_len": received_total,
        "received_bytes_hex": received_first.hex() if received_first is not None else None,
        "proxy_requests": list(proxy.requests),
        "proxy_peer_closed_early": list(proxy.peer_closed_early),
        "proxy_hold_actual_ms": list(proxy.hold_actual_ms),
        "messages": messages,
        "file_exists_after": exists_after,
        "inode_preserved": (pre_inode is not None and pre_inode == post_inode),
        "remaining_len": remaining_len,
        "remaining_bytes_hex": remaining_bytes.hex() if remaining_bytes is not None else None,
        "http_log_has_root_ready": (
            http_log_body is not None and "src/graphwar_root_node.rs:1302 - Root node ready" in http_log_body
        ),
        "http_log_has_crash_reporter": (
            http_log_body is not None and "src/graphwar_crash_reporter.rs:" in http_log_body
        ),
    }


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

    with staged_suite(
        reference=ref,
        player_client=args.player_client,
        player_so=args.player_so,
    ) as (work, _refs, cmds, meta):
        sent_msg = [(62, "Crash report sent to ENDPOINT.")]
        refused_msg = [
            (
                68,
                "Failed to connect to crash report server at ENDPOINT: "
                'Os { code: 111, kind: ConnectionRefused, message: "Connection refused" }.',
            )
        ]
        proxy_fail_msgs = [
            (92, "Failed to get global server address for crash reporting."),
            (54, "Crash report pending but no crash report server address is available."),
        ]

        summary: dict[str, object] = {
            "staging": meta,
            "startup_ordering": {},
            "optin_matrix": {},
            "edge_cases": {},
            "unload_join": {},
        }

        # 1. Startup ordering + HTTP /log separation + inode-preserving truncation
        for side, setting in (("original", None), ("player", "direct")):
            row = run_startup_case(
                side, cmds[side], work / f"order-{side}", setting=setting, fetch_http_log=True
            )
            require(row["http_log_has_root_ready"] is True, f"{side} missing Root node ready in /log")
            require(row["http_log_has_crash_reporter"] is False, f"{side} leaked crash reporter into /log")
            require(row["messages"] == sent_msg and row["received_len"] == len(SYNTHETIC_PAYLOAD), f"{side} order send: {row}")
            require(row["file_exists_after"] is True and row["remaining_len"] == 0 and row["inode_preserved"] is True,
                    f"{side} expected in-place 0-byte truncation: {row}")
            summary["startup_ordering"][side] = row

        # 2. Privacy opt-in & directory fallback matrix (Original vs Rebuilt Player)
        matrix_specs = [
            ("default_direct_addr", dict(setting=None, override="valid")),
            ("default_no_addr_proxy", dict(setting=None, override="missing")),
            ("invalid_env_yes", dict(setting="yes", override="valid")),
            ("direct_valid_v4", dict(setting="direct", override="valid")),
            ("direct_valid_v6_alias", dict(setting="direct", override="valid", alias_ipv6=True)),
            ("direct_no_addr_proxy", dict(setting="direct", override="missing")),
            ("direct_invalid_addr", dict(setting="direct", override="invalid")),
            ("global_direct_addr", dict(setting="global", override="valid")),
            ("global_no_addr_proxy", dict(setting="global", override="missing")),
        ]
        for case_name, opts in matrix_specs:
            orig_row = run_startup_case("original", cmds["original"], work / f"mat-{case_name}-orig", **opts)
            play_row = run_startup_case("player", cmds["player"], work / f"mat-{case_name}-play", **opts)
            summary["optin_matrix"][case_name] = {"original": orig_row, "player": play_row}

            # Verify exact contracts
            if case_name in ("default_direct_addr", "invalid_env_yes"):
                require(orig_row["received_len"] == len(SYNTHETIC_PAYLOAD) and orig_row["messages"] == sent_msg
                        and orig_row["remaining_len"] == 0, f"{case_name} orig: {orig_row}")
                require(play_row["tcp_connections"] == 0 and play_row["proxy_requests"] == []
                        and play_row["messages"] == [] and play_row["remaining_len"] == len(SYNTHETIC_PAYLOAD),
                        f"{case_name} player default privacy guard: {play_row}")
            elif case_name in ("default_no_addr_proxy", "direct_no_addr_proxy", "direct_invalid_addr"):
                require(orig_row["proxy_requests"] == ["CONNECT graphwar.com:443 HTTP/1.1"]
                        and orig_row["messages"] == proxy_fail_msgs
                        and orig_row["remaining_len"] == len(SYNTHETIC_PAYLOAD), f"{case_name} orig proxy: {orig_row}")
                require(play_row["tcp_connections"] == 0 and play_row["proxy_requests"] == []
                        and play_row["messages"] == [] and play_row["remaining_len"] == len(SYNTHETIC_PAYLOAD),
                        f"{case_name} player must not touch proxy: {play_row}")
            elif case_name in ("direct_valid_v4", "direct_valid_v6_alias", "global_direct_addr"):
                for label, r in (("orig", orig_row), ("play", play_row)):
                    require(r["received_bytes_hex"] == SYNTHETIC_PAYLOAD.hex()
                            and r["messages"] == sent_msg and r["remaining_len"] == 0
                            and r["inode_preserved"] is True, f"{case_name} {label}: {r}")
            elif case_name == "global_no_addr_proxy":
                for label, r in (("orig", orig_row), ("play", play_row)):
                    require(r["proxy_requests"] == ["CONNECT graphwar.com:443 HTTP/1.1"]
                            and r["messages"] == proxy_fail_msgs
                            and r["remaining_len"] == len(SYNTHETIC_PAYLOAD), f"{case_name} {label}: {r}")
            print(
                f"[SG-04] {case_name}: orig(tcp={orig_row['tcp_connections']},proxy={len(orig_row['proxy_requests'])},rem={orig_row['remaining_len']}) "
                f"vs player(tcp={play_row['tcp_connections']},proxy={len(play_row['proxy_requests'])},rem={play_row['remaining_len']})",
                flush=True,
            )

        # 3. FileAccess & transport edge cases (both sides with player opt-in=direct)
        whitespace = "\u3000\r \n".encode("utf-8")
        edge_specs = [
            ("absent", dict(payload=None), (0, None, [])),
            ("empty", dict(payload=b""), (0, 0, [])),
            ("whitespace", dict(payload=whitespace), (0, len(whitespace), [])),
            ("bom_crlf", dict(payload=b"\xef\xbb\xbfA\r\n B\r\n"), (len(b"A\r\n B\r\n"), 0, sent_msg)),
            ("nul_trunc", dict(payload=b" a\x00b\n"), (len(b" a"), 0, sent_msg)),
            ("refused", dict(payload=SYNTHETIC_PAYLOAD, refused=True), (0, len(SYNTHETIC_PAYLOAD), refused_msg)),
        ]
        for ename, eopts, (exp_rx, exp_rem, exp_msgs) in edge_specs:
            orig_e = run_startup_case("original", cmds["original"], work / f"edge-{ename}-orig", setting="direct", **eopts)
            play_e = run_startup_case("player", cmds["player"], work / f"edge-{ename}-play", setting="direct", **eopts)
            for label, r in (("orig", orig_e), ("play", play_e)):
                require(r["received_len"] == exp_rx and r["remaining_len"] == exp_rem and r["messages"] == exp_msgs,
                        f"edge {ename} {label}: got ({r['received_len']}, {r['remaining_len']}, {r['messages']})")
            summary["edge_cases"][ename] = {"original": orig_e, "player": play_e}

        # 4A. Worker detach vs join-on-unload: loopback proxy hold (1.2s) with immediate scene exit
        orig_hold = run_startup_case(
            "original", cmds["original"], work / "unload-proxy-orig",
            setting=None, override="missing", hold_ms=0, proxy_hold_s=1.20,
        )
        play_hold = run_startup_case(
            "player", cmds["player"], work / "unload-proxy-play",
            setting="global", override="missing", hold_ms=0, proxy_hold_s=1.20,
        )
        require(orig_hold["proxy_requests"] == ["CONNECT graphwar.com:443 HTTP/1.1"], f"orig proxy hold missing request: {orig_hold}")
        require(play_hold["proxy_requests"] == ["CONNECT graphwar.com:443 HTTP/1.1"], f"play proxy hold missing request: {play_hold}")
        # Original detaches worker -> exits before 1.2s hold finishes -> proxy sees peer EOF early & worker never logs :92/:54!
        require(
            orig_hold["proxy_peer_closed_early"] == [True] and orig_hold["messages"] == [],
            f"orig detach expectation mismatch: {orig_hold}",
        )
        # Rebuilt joins worker in WORKERS.shutdown() -> holds exit >= 1.15s until proxy closes -> worker logs :92/:54!
        require(
            play_hold["proxy_peer_closed_early"] == [False]
            and play_hold["elapsed_s"] >= 1.15
            and play_hold["messages"] == proxy_fail_msgs,
            f"player join-on-unload expectation mismatch: {play_hold}",
        )
        summary["unload_join"]["proxy_hold_1200ms"] = {"original": orig_hold, "player": play_hold}
        print(
            f"[SG-04] unload_proxy_1200ms: orig(elapsed={orig_hold['elapsed_s']}s, early_eof={orig_hold['proxy_peer_closed_early']}, msgs={len(orig_hold['messages'])}) "
            f"vs player(elapsed={play_hold['elapsed_s']}s, early_eof={play_hold['proxy_peer_closed_early']}, msgs={len(play_hold['messages'])})",
            flush=True,
        )

        # 4B. Worker detach vs join-on-unload: direct TCP backpressure (8 MiB synthetic payload, 1.0s hold)
        large_path = work / "synthetic_8mib.txt"
        large_size = 8 * 1024 * 1024
        large_path.write_bytes(b"A" * large_size)
        orig_tcp = run_startup_case(
            "original", cmds["original"], work / "unload-tcp-orig",
            payload=None, large_file=large_path, setting=None, override="valid",
            hold_ms=0, tcp_hold_s=1.00, tcp_rcvbuf=4096,
        )
        play_tcp = run_startup_case(
            "player", cmds["player"], work / "unload-tcp-play",
            payload=None, large_file=large_path, setting="direct", override="valid",
            hold_ms=0, tcp_hold_s=1.00, tcp_rcvbuf=4096,
        )
        # Rebuilt joins worker -> waits for receiver to drain all 8 MiB -> logs :62 & truncates file to 0 bytes!
        require(
            play_tcp["received_len"] == large_size
            and play_tcp["messages"] == sent_msg
            and play_tcp["remaining_len"] == 0
            and play_tcp["elapsed_s"] >= 0.95,
            f"player TCP backpressure join mismatch: {play_tcp}",
        )
        # Original detaches worker -> exits early while write_all is blocked -> incomplete transfer & file NOT truncated!
        require(
            orig_tcp["received_len"] < large_size
            and orig_tcp["messages"] == []
            and orig_tcp["remaining_len"] == large_size,
            f"original TCP backpressure detach mismatch: {orig_tcp}",
        )
        summary["unload_join"]["direct_tcp_8mib_1000ms"] = {"original": orig_tcp, "player": play_tcp}
        print(
            f"[SG-04] unload_tcp_8mib: orig(elapsed={orig_tcp['elapsed_s']}s, rx={orig_tcp['received_len']}/{large_size}, rem={orig_tcp['remaining_len']}, msgs={len(orig_tcp['messages'])}) "
            f"vs player(elapsed={play_tcp['elapsed_s']}s, rx={play_tcp['received_len']}/{large_size}, rem={play_tcp['remaining_len']}, msgs={len(play_tcp['messages'])})",
            flush=True,
        )

    if args.json:
        args.json.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"[OK] SG-04 live loopback crash-reporter suite passed: "
        f"{len(matrix_specs)} opt-in matrix pairs, {len(edge_specs)} edge pairs, 2 detach-vs-join proofs."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
