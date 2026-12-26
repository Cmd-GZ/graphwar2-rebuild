"""Check the seven implemented rows with historical na=unknown against 2.0.60."""

import argparse
import json
import struct
import subprocess
from hashlib import sha256
from pathlib import Path

from backend_subscription_oracle import HIGH, PROXY, Probe
from crossarch_emu import SO_ANDROID, SO_LINUX
from linux_oracle import ROOT, SHA256
from module_container_oracle import ANDROID
from setup_request_oracle import Requests
from v2_task_d12_calls import LinuxElf


def source(f):
    return (ROOT.parent / f).read_text(encoding="utf-8")


def rows(table, idx=0):
    fields = [
        line.split("\t")
        for line in source(f"re/fixtures/{table}.tsv").splitlines()
        if line and not line.startswith("#")
    ]
    return {int(f[idx], 16): f for f in fields if f[idx].startswith("0x")}


class Audit:
    def __init__(self):
        self.elf = LinuxElf(Path(SO_LINUX))
        assert (
            sha256(self.elf.data).hexdigest() == SHA256
            and sha256(Path(SO_ANDROID).read_bytes()).hexdigest() == ANDROID
        )
        assert self.elf.rel[0x9BAC98] == 0x3C2530
        self.symbols = {}
        for line in subprocess.check_output(["nm", "-CS", SO_ANDROID], text=True).splitlines():
            cols = line.split(None, 3)
            if len(cols) == 4 and cols[2].lower() == "t":
                self.symbols.setdefault(int(cols[0], 16), []).append(cols[3])

        self.coverage = rows("function_coverage")
        self.unknown = {p: f for p, f in self.coverage.items() if f[13] == "unknown"}
        self.ledger = rows("na_ledger_full")
        self.t82 = rows("f3_triage")
        self.shared = rows("shared_entries", 1)
        self.triage = rows("global_triage")
        assert len(self.coverage) == 527 and len(self.unknown) == 7
        self.evidence = {}

    def record(self, pc, owner, arm, expected, detail, slot=None):
        f = self.unknown[pc]
        start, stop = self.elf.fde_of(pc)
        assert f[6] == "F1" and self.ledger[pc][4] == self.t82[pc][4] == "unknown"
        assert self.ledger[pc][-1].startswith(self.t82[pc][-1]) and self.ledger[pc][5].startswith("T82:")
        assert owner in f[1] and self.triage[pc][6:8] == ["implemented", "F1"]
        kind = self.t82[pc][3].split("⇒机器候选=")[1]
        assert kind == ("na:gdext-glue" if slot else "real-missing")
        assert self.ledger[pc][5] in {
            "T82:148",
            "T82:149",
            "T82:150",
            "T82:151",
            "T82:154",
            "T82:155",
            "T82:156",
        }
        assert f[14].startswith("full#") and self.ledger[pc][-1].startswith(f[14].split(" ", 1)[1])
        path, line = f[5].split(":")
        code = source(path).splitlines()
        assert f"fn {owner}(" in code[int(line) - 1]
        assert any(expected in name for name in self.symbols[arm])
        if slot:
            role = "fn-once" if slot == 0x961FC0 else "fn-mut"
            assert self.shared[pc][0] == f[5] and self.shared[pc][4] == role
            assert self.elf.rel_by_target[pc] == [slot] and start == pc
        else:
            role = "internal"
            assert start != pc and start not in self.coverage and self.triage[start][7] == "dup:represented"
            assert hex(pc) in self.triage[start][-1]
        loc = ",".join(f"{m[4:]}:{line}:{c}" for m, line, c in self.elf.fn_locations(pc))
        self.evidence[pc] = (
            hex(pc),
            self.ledger[pc][5],
            kind,
            f"{start:#x}..{stop:#x}",
            loc,
            role,
            hex(slot) if slot else "-",
            hex(arm),
            owner,
            f[5],
            detail,
        )

    def buttons(self):
        pid = 0x80000001
        q = Requests(pid, [])
        keys = {
            "RemovePlayerButton": (0x4C5D60, 0x95F018, 0x4C9F74, 12, 270, 194, "remove_player"),
            "AddSoldierButton": (0x4C5C00, 0x95F058, 0x4CA054, 16, 277, 198, "add_soldier"),
            "RemoveSoldierButton": (0x4C5CB0, 0x95F098, 0x4CA134, 17, 284, 202, "remove_soldier"),
        }
        for live in (False, True):
            if live:
                q.run("open")
            wanted = []
            for name, box, vt in q.buttons:
                if name not in keys:
                    continue
                pc, table, arm, tag, setup, client, request = keys[name]
                assert vt == table and q.rq(vt + 32) == pc and q.u32(box + 8) == pid
                assert self.elf.fn_locations(pc) == [
                    ("src/graphwar_game_client.rs", client, 26),
                    ("src/graphwar_setup_control.rs", setup, 72),
                ]
                assert 0x3D3530 in self.elf.callees_of(pc) and self.elf.rel[0x9BAC80] == 0x3D3530
                q.invoke_sparse(pc, box, 1, 0)
                if live:
                    wanted.append((tag, {name.removesuffix("Button") + "Request": {"player_id": pid}}))
                assert [(t, json.loads(s)) for t, s in q.wires()] == wanted
                assert q.rq(q.backend - 8) == 0 and (not live or q.rq(q.queue + 16) == 0)
                if live:
                    for module, arg in [
                        ("setup_control", f"backend.borrow_mut().request_{request}(player_id)"),
                        ("backend", f"client.request_{request}(player_id)"),
                        ("game_client", f"pub fn request_{request}("),
                    ]:
                        assert arg in source(f"src/graphwar_{module}.rs")
                    self.record(
                        pc,
                        "connect_entry_buttons",
                        arm,
                        "GraphwarSetupControl::connect_entry_buttons::{{closure}}",
                        f"{name} tag={tag} pid={pid}",
                        vt + 32,
                    )
            assert len(wanted) == 3 * int(live)

    def backend(self):
        p = Probe()
        p.run("tick_event", 17)
        p.run("open")
        [(tag, _, key)] = p.proxies()
        assert "subscriptions.borrow_mut().get_mut(&id)" in source("src/graphwar_backend.rs")
        assert (
            (tag, key) == (0, 1)
            and PROXY == 0x961FA8
            and self.elf.rip_target(
                next(i for i in self.elf.disasm_fde(0x515320) if i.address == 0x515374)
            )
            == PROXY
        )
        evt = p.alloc(72)
        p.wr(evt, struct.pack("<QI60x", HIGH, 123))
        for id_ in (key, key + 98):
            # Construct a separate, owned capture. The consuming call releases its Rc.
            refs = p.rq(p.table)
            p.wq(p.table, refs + 1)
            box = p.alloc(16)
            p.wr(box, struct.pack("<QQ", p.table, id_))
            for off, pc, arm, expected in (
                (32, 0x5153F0, 0x407688, "GraphwarBackend::subscribe_to_event_with_id::{{closure}}"),
                (24, 0x520100, 0x4163C4, "FnOnce::call_once{{vtable.shim}}"),
            ):
                assert p.rq(PROXY + off) == pc and self.elf.fn_locations(pc) == [
                    ("src/graphwar_backend.rs", 359, 49)
                ]
                assert pc not in p.hook_funcs
                p.notifications.clear()
                p.invoke_sparse(pc, box, evt)
                assert p.notifications == ([(17, 0, 123)] if id_ == key else [])
                assert p.rq(p.table + 16) == 0 and p.rq(p.table) == refs + (off == 32)
                if id_ == key:
                    role = "consumes Rc" if off == 24 else "borrows Rc"
                    self.record(
                        pc,
                        "subscribe_to_event_with_id",
                        arm,
                        expected,
                        f"event_proxy {role}",
                        PROXY + off,
                    )

    def math(self):
        pc = 0x4EB86A
        assert self.elf.fde_of(pc) == (0x4EB830, 0x4EB920) and self.elf.rel[0x9BC250] == 0x4EB830
        block = {i.address: i for i in self.elf.disasm_fde(pc)}
        for loc_site, panic_site, line in [(0x4EB90D, 0x4EB91A, 52), (0x4EB8FC, 0x4EB907, 53)]:
            assert self.elf.location_at(self.elf.rip_target(block[loc_site])) == (
                "src/math_function.rs",
                line,
                43,
            )
            assert self.elf.rel[self.elf.rip_target(block[panic_site])] == 0x91DE4E
        message = next(i for i in self.elf.disasm_fde(0x91DE4E) if i.address == 0x91DE7E)
        assert self.elf.rd(self.elf.rip_target(message) + 1, 13) == b"removal index"
        assert block[0x4EB887].op_str == "0x4eb9d0"
        assert block[0x4EB88C].op_str == "r13, qword ptr [rsp]"
        assert block[0x4EB8A0].op_str == "r13, rbx"
        ins = [i for i in block.values() if i.address <= pc < i.address + i.size]
        assert len(ins) == 1 and ins[0].address == 0x4EB868 and ins[0].bytes == b"\x83\xc0\xfd"
        assert (
            self.elf.rip_target(next(i for i in self.elf.disasm_fde(0x51D080) if i.address == 0x51D312))
            == 0x9BC250
        )
        self.record(
            pc, "remove_offset", 0x44510C, "MathFunction::remove_offset", "0xfd immediate in add eax,-3"
        )
        pc = 0x4ECCB3
        ins = {i.address: i for i in self.elf.disasm_fde(pc)}
        assert self.elf.fde_of(pc) == (0x4EC160, 0x4ED66E) and ins[pc].mnemonic == "add"
        assert [i.address for i in ins.values() if i.mnemonic == "jmp" and i.op_str == hex(pc)] == [
            0x4ED20A
        ]
        assert (
            ins[0x4ECCAD].mnemonic == "jne"
            and ins[0x4ECCAD].size == 6
            and ins[0x4ECCAD].op_str == "0x4ed1d4"
        )
        assert sum(i.mnemonic == "call" and i.op_str == "0x4ec160" for i in ins.values()) == 19
        assert 0x1C3CFC + struct.unpack("<i", self.elf.rd(0x1C3CFC + 10 * 4, 4))[0] == 0x4ECC4B
        assert ins[0x4ECC6D].operands[1].imm == int.from_bytes(b"log(", "little")
        self.record(
            pc,
            "to_string_recursive",
            0x445A38,
            "MathFunction::to_string_recursive",
            "join after log child, 19 direct self-calls in FDE",
        )

    def run(self):
        self.buttons()
        self.backend()
        self.math()
        assert set(self.evidence) == set(self.unknown)
        print(
            "ledger_va\torigin\tcandidate_t82\tlinux_fde\tlinux_locs\trole\tlinux_slot\tandroid_va\tmethod\tcurrent_pin\tdetail"
        )
        for _, row in sorted(self.evidence.items()):
            print(*row, sep="\t")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O, the upstream oracles require assertions.")
    Audit().run()


if __name__ == "__main__":
    main()
