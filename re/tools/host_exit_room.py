"""Drive only a private Xvfb window of a freshly staged local game."""

import ctypes as c
import os
from pathlib import Path
import select
import signal
import subprocess
import time

from host_exit_watch import HOST, require
from xvfb_screen import screen_args


class ClientMessage(c.Structure):
    _fields_ = [
        ("type", c.c_int),
        ("serial", c.c_ulong),
        ("sent", c.c_int),
        ("display", c.c_void_p),
        ("window", c.c_ulong),
        ("kind", c.c_ulong),
        ("format", c.c_int),
        ("data", c.c_long * 5),
        ("pad", c.c_long * 12),
    ]


def wm(server, display, window=None):
    """Define ICCCM atoms before Godot starts. Only request a normal window close."""
    require(server.poll() is None, "display ended")
    x = c.CDLL("libX11.so.6")
    x.XOpenDisplay.argtypes = [c.c_char_p]
    x.XOpenDisplay.restype = c.c_void_p
    x.XInternAtom.argtypes = [c.c_void_p, c.c_char_p, c.c_int]
    x.XInternAtom.restype = c.c_ulong
    x.XCloseDisplay.argtypes = [c.c_void_p]
    conn = x.XOpenDisplay(display.encode("ascii"))
    require(bool(conn), "private X connection")
    try:
        atoms = [
            x.XInternAtom(conn, name, int(window is not None))
            for name in (b"WM_PROTOCOLS", b"WM_DELETE_WINDOW", b"WM_TAKE_FOCUS")
        ]
        require(all(atoms), "missing WM atoms")
        if window is not None:
            event = ClientMessage(type=33, display=conn, window=window, kind=atoms[0], format=32)
            event.data[0] = atoms[1]
            x.XSendEvent.argtypes = [
                c.c_void_p,
                c.c_ulong,
                c.c_int,
                c.c_long,
                c.POINTER(ClientMessage),
            ]
            require(x.XSendEvent(conn, window, 0, 0, c.byref(event)), "close request")
    finally:
        x.XCloseDisplay(conn)


def drive(proc, server, work, env, log, debug):
    def call(*args, ok=(0,)):
        require(proc.poll() is None and server.poll() is None, "early exit")
        result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=8)
        require(result.returncode in ok, (args[0], result.returncode))
        return result.stdout.strip()

    def tool(*args, ok=(0,)):
        return call("/usr/bin/xdotool", *args, ok=ok)

    def owns(window):
        pid = int(tool("getwindowpid", window))
        task = Path("/proc") / str(pid)
        if not (task / "exe").samefile(work / HOST):
            return False
        if not debug:
            return proc.pid == pid
        [parent] = [
            s.split()[1]
            for s in (task / "status").read_text().splitlines()
            if s.startswith("PPid:")
        ]
        return int(parent) == proc.pid

    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        ids = tool("search", "--onlyvisible", "--name", "Graphwar", ok=(0, 1)).splitlines()
        if len(ids) == 1 and owns(ids[0]):
            window = ids[0]
            if "WIDTH=1920\nHEIGHT=1160" in tool("getwindowgeometry", "--shell", window):
                break
        time.sleep(0.25)
    else:
        raise TimeoutError("no matching game window")
    require(
        "WM_DELETE_WINDOW" in call("/usr/bin/xprop", "-id", window, "WM_PROTOCOLS"), "not closable"
    )
    time.sleep(4)
    tool("windowfocus", "--sync", window)
    # Battle, create, add a low bot, simultaneous mode, start.
    for x, y in [(1344, 622), (765, 1107), (1646, 989), (628, 340), (958, 986), (963, 1102)]:
        require(owns(window) and tool("getwindowfocus") == window, "changed focus")
        tool("mousemove", str(x), str(y))
        time.sleep(0.2)
        tool("click", "1")
        time.sleep(3)
    if debug:
        deadline = time.monotonic() + 40
        while b"\nHOST_WORKER returned\n" not in log.read_bytes():
            require(proc.poll() is None and time.monotonic() < deadline, "no completed search")
            time.sleep(0.25)
        time.sleep(3)
    else:
        time.sleep(16)
    require(owns(window), "changed game window")
    wm(server, env["DISPLAY"], int(window))
    return proc.wait(timeout=30)


def play(cmd, work, env, output, debug):
    """Use a fresh local display and credentials isolated from the calling desktop."""
    require("DISPLAY" not in env and "XAUTHORITY" not in env, "non-private display")
    env.update(LIBGL_ALWAYS_SOFTWARE="1", MESA_SHADER_CACHE_DISABLE="true", LP_NUM_THREADS="5")
    xcmd = ["/usr/bin/Xvfb", "-displayfd", "1", "-nolisten", "tcp", "-noreset", *screen_args()]
    with subprocess.Popen(
        xcmd, env=env, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL
    ) as server:
        try:
            require(select.select([server.stdout], [], [], 12)[0], "display timeout")
            number = server.stdout.readline().strip()
            require(number.isdigit(), "no Xvfb display")
            env["DISPLAY"] = f":{int(number)}"
            wm(server, env["DISPLAY"])
            with output.open("xb") as stream:
                proc = subprocess.Popen(
                    cmd,
                    cwd=work,
                    env=env,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                )
                try:
                    return drive(proc, server, work, env, output, debug)
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGTERM)
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid, signal.SIGKILL)
                            proc.wait()
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
