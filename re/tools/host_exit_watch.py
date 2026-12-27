"""Linux 2.0.60 host. Observe only the lifecycle of the child launched by host_exit.py."""

import json
import mmap
import os
from pathlib import Path

HOST, LIB = "Graphwar.x86_64", "libgraphwarrust.so"
DEINIT, CALLBACK = 0x2FF0C78, 0x436240
CLOSE, POST = 0x149BEA7, 0x149BEAC
PRESENT = "original-executable-pages-present"
ABSENT = "no-library-mapping-in-snapshot"
EVENTS = ["dispatch2", "enter2", "dispatch1", "enter1", "dispatch0", "enter0", "close", "return"]


# Use the same map predicate as the earlier offline controls.

PAGE = 4096


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def page_state(maps, host, library, base):
    """host/library: (pathname, inode, maps-device-string) from a verified load.

    Input must be an unfiltered /proc/PID/maps snapshot while the main task still
    exists. A pair of snapshots cannot establish a syscall or continuous lifetime.
    """
    require(base > 0 and base % PAGE == 0 and maps.endswith("\n"), "bad bias or output")
    require(host[1] and library[1] and host[1:] != library[1:], "bad file identity")
    start, end = base + 0x37B000, base + 0x950000
    pos = start
    host_seen = so_seen = overlap = False
    previous = 0
    sentinels = set()
    for line in maps.splitlines():
        area, mode, offset, dev, ino, *rest = line.split(maxsplit=5)
        path = rest[0] if rest else ""
        lo, hi = (int(x, 16) for x in area.split("-"))
        require(previous <= lo < hi and not (lo | hi) % PAGE, "partial or overlapping maps")
        previous = hi
        key = path, int(ino), dev
        if path in ("[stack]", "[vdso]"):
            sentinels.add(path)
        for identity in (host, library):
            if path.removesuffix(" (deleted)") == identity[0]:
                require(key == identity, "stale mapping or replaced file")
            if key[1:] == identity[1:] and path != identity[0]:
                raise ValueError("aliased mapping")
        x = "x" in mode
        if key == host and x and lo <= 0x149BEA7 < 0x149BEAC < hi:
            host_seen = int(offset, 16) == lo - 0x400000
        if key == library:
            so_seen = True
            if x:
                require(
                    lo == pos and hi <= end and int(offset, 16) == lo - start + 0x37A000,
                    "unexpected executable extent or file offset",
                )
                pos = hi
        if lo < end and hi > start:
            overlap = True
            require(key == library and x, "replacement mapping or permission change")
    require(host_seen and len(sentinels) == 2, "missing host, stack or vDSO")
    if not so_seen and not overlap:
        return ABSENT
    require(pos == end, "partial or inconsistent mapping")
    return PRESENT


def mapping(snapshot, path):
    [first] = [
        row
        for line in snapshot.splitlines()
        if len(row := line.split(maxsplit=5)) == 6 and row[5] == str(path) and int(row[2], 16) == 0
    ]
    return (first[5], int(first[4]), first[3]), int(first[0].split("-")[0], 16)


def identify(snapshot, path):
    """Compare procfs device numbers, including on Btrfs subvolumes."""
    key, start = mapping(snapshot, path)
    # The path's st_dev can differ from the mapping device. Make a local
    # read-only mapping of the verified file and use the same Linux interface.
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), PAGE, access=mmap.ACCESS_READ):
        reference, _ = mapping(Path("/proc/self/maps").read_text(), path)
        require(
            key == reference and key[1] == os.fstat(stream.fileno()).st_ino,
            "unexpected mapped file",
        )
    return key, start


class Sequence:
    def __init__(self, base):
        self.base = base
        self.pair = self.dispatch_sp = self.loader = None
        self.summary = {"events": []}

    def hit(self, pc, reg, word, pages):
        """Arguments are lookups for registers, fixed return PCs on the stack, and map state."""
        events = self.summary["events"]
        n = len(events)
        require(n < len(EVENTS), "duplicate event")
        name = EVENTS[n]
        sp = reg("rsp")
        if n < 6:
            require(pages() == PRESENT, "mapping changed during deinit")
            level = 2 - n // 2
            pair = reg("rbx"), reg("rdi")
            require(all(pair) and reg("esi") == level, "bad callback pair or level")
            if not n:
                self.pair = pair
            require(self.pair == pair, "extension or userdata changed")
            if n % 2 == 0:
                require(pc == DEINIT and reg("rax") == self.base + CALLBACK, "dispatch")
                self.dispatch_sp = sp
            else:
                require(
                    pc == self.base + CALLBACK
                    and sp + 8 == self.dispatch_sp
                    and word(sp) == DEINIT + 2,
                    "callback stack",
                )
        else:
            require(reg("r12") == self.pair[0] and reg("rbx"), "different extension")
            loader = reg("rbx"), sp
            if n == 6:
                require(pc == CLOSE and reg("rdi") == reg("rsi") != 0, "missing handle")
                # Linux wrapper reserves 8 bytes. The loader saves rbx.
                require(word(sp + 8) == 0x312514B and word(sp + 24) == 0x2FE3F7A, "caller chain")
                self.loader = loader
                self.summary["before"] = pages()
                require(self.summary["before"] == PRESENT, "not mapped before dlclose")
            else:
                require(pc == POST and self.loader == loader, "unpaired dlclose return")
                self.summary.update(after=pages(), result=reg("eax") & 0xFFFFFFFF)
        events.append(name)


START, FINISH = 0x47A300, 0x438815


def start_time(raw, tid):
    # A thread name may itself contain spaces and closing parentheses.
    require(raw.startswith(f"{tid} (") and ") " in raw, "invalid task row")
    fields = raw.rsplit(") ", 1)[-1].split()
    require(len(fields) >= 20 and int(fields[19]) > 0, "incomplete task row")
    return int(fields[19])


class Search:
    """Observe one completed search in a low-difficulty local match."""

    def __init__(self, pid, base):
        self.pid, self.base = pid, base
        self.task = self.stack = None
        self.returned = self.exited = False

    def hit(self, pc, thread, sp, word):
        number, tid, started = thread
        require(
            number > 0 and tid > 0 and tid != self.pid and started and started > 0, "wrong worker"
        )
        if pc == self.base + START:
            require(self.task is None, "another search")
            require(sp != 0 and word(sp) == self.base + FINISH, "wrong search caller")
            self.task, self.stack = thread, sp
            return "search"
        require(
            pc == self.base + FINISH and self.task == thread and not self.returned,
            "unpaired return",
        )
        require(sp == self.stack + 8, "different stack")
        self.returned = True
        return "returned"

    def exit(self, number):
        if self.task and self.task[0] == number:
            require(self.returned and not self.exited, "worker exited out of order")
            self.exited = True
            return True
        return False

    def complete(self, lookup):
        require(self.returned and self.exited, "missing worker events before deinit")
        require(lookup(self.task[1]) is None, "task still present or ID reused")
        return "task-gone"


def observe(room=False):
    import gdb

    child = gdb.selected_inferior()
    pid = child.pid
    require(
        pid > 0 and len(gdb.inferiors()) == 1 and not gdb.parameter("non-stop"), "all-stop child"
    )
    maps = Path(f"/proc/{pid}/maps")
    cwd = Path.cwd()
    initial = maps.read_text()
    host, entry = identify(initial, cwd / HOST)
    lib, base = identify(initial, cwd / LIB)
    require(entry == 0x400000, "unexpected host bias")
    require(bytes(child.read_memory(DEINIT, 2)) == bytes.fromhex("ff d0"), "callback instruction")
    require(
        bytes(child.read_memory(CLOSE, 7)) == bytes.fromhex("e8 24 bb f6 fe 85 c0"),
        "close instruction",
    )
    if room:
        call = bytes(child.read_memory(base + FINISH - 5, 5))
        require(
            call[0] == 0xE8 and int.from_bytes(call[1:], "little", signed=True) == START - FINISH,
            "search instruction",
        )
    seq = Sequence(base)

    def pages():
        require(
            child.pid == pid and all(t.is_stopped() for t in child.threads()), "unstable snapshot"
        )
        return page_state(maps.read_text(), host, lib, base)

    require(pages() == PRESENT, "initial load")

    def breakpoint(pc):
        return gdb.Breakpoint(f"*{pc:#x}", type=gdb.BP_HARDWARE_BREAKPOINT, internal=True)

    shutdown = (base + CALLBACK, POST)
    solve = (base + START, base + FINISH)
    sites = {pc: breakpoint(pc) for pc in (DEINIT, CLOSE, *(solve if room else shutdown))}

    def lookup(tid):
        try:
            return start_time((maps.parent / "task" / str(tid) / "stat").read_text(), tid)
        except FileNotFoundError:
            return None

    def worker_marker(key):
        print("HOST_WORKER " + key, flush=True)

    if room:
        search = Search(pid, base)

        def on_exit(event):
            if search.exit(event.inferior_thread.global_num):
                worker_marker("exited")

        gdb.events.thread_exited.connect(on_exit)

    def reg(name):
        return int(gdb.parse_and_eval("$" + name))

    def word(slot):
        return int.from_bytes(child.read_memory(slot, 8), "little")

    ended = []
    gdb.events.exited.connect(lambda e: ended.append(getattr(e, "exit_code", None)))
    for _ in range(128):
        # Keep thread-exited callbacks visible in the transcript.
        gdb.execute("continue")
        if ended:
            require(ended == [0] and reg("_exitcode") == 0, "child exit")
            seq.summary["exit"] = 0
            print("HOST_EXIT " + json.dumps(seq.summary), flush=True)
            return
        require(child.pid == pid and child == gdb.selected_inferior(), "changed inferior")
        pc = reg("rip")
        require(pc in sites, "unclassified stop")
        if pc == DEINIT and reg("rax") != base + CALLBACK:
            continue
        if pc in (CLOSE, POST) and (not seq.pair or reg("r12") != seq.pair[0]):
            continue
        thread = gdb.selected_thread()
        if room and pc in solve:
            require(thread.ptid[0] == pid and pages() == PRESENT, "wrong process")
            tid = thread.ptid[1]
            worker_marker(search.hit(pc, (thread.global_num, tid, lookup(tid)), reg("rsp"), word))
            continue
        require(thread.ptid[:2] == (pid, pid), "not the main thread")
        if room and not seq.pair:
            require(pc == DEINIT, "unexpected shutdown start")
            worker_marker(search.complete(lookup))
            gdb.events.thread_exited.disconnect(on_exit)
            for key in solve:
                sites.pop(key).delete()
            sites.update({key: breakpoint(key) for key in shutdown})
        seq.hit(pc, reg, word, pages)
        print("HOST_MARK " + seq.summary["events"][-1], flush=True)
        if seq.summary["events"][-1] == "enter0":
            # No breakpoint on a library that might soon be unmapped.
            sites.pop(base + CALLBACK).delete()
    raise ValueError("stop limit")
