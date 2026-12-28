"""Resolve manager callbacks when Rust's legacy symbols omit generic arguments."""

from capstone.x86_const import (
    X86_OP_IMM,
    X86_OP_MEM,
    X86_OP_REG,
    X86_REG_RIP,
    X86_REG_RSI,
)

from campaign_dispatch import calls, function_insns
from linux_oracle import _require as check
from player_machine import rustc_196


def legacy_manager(vm, name):
    """Accept only a single constructor spelling from a matching producer."""
    base = "gw2_rebuild::" + name
    old = any(n == base + "::new" for _, n in vm.symbols)
    if old:
        check(rustc_196(vm.binary_file), "unverified legacy manager compiler")
        check(
            not any(n == "<" + base + ">::new" for _, n in vm.symbols),
            "mixed constructor names",
        )
    return old


def rc_drop(vm, caller):
    drops = set(vm.sites("alloc::rc::Rc<T,A>::drop_slow"))
    targets = {t for _, _, t in calls(vm, caller) if t in drops}
    check(len(targets) == 1, ("ambiguous Rc cleanup", hex(caller), targets))
    return targets.pop()


def soldier_callback(vm, mutable, method, constructor):
    """Use the installed closure's handler argument and tail call, then compare Rc owners."""
    weak = set(vm.sites("gw2_rebuild::weak_caller::WeakCaller::call"))
    body = list(function_insns(vm, mutable))
    pairs = []
    for load, jump in zip(body, body[1:]):
        if not (
            jump.mnemonic == "jmp"
            and jump.operands[0].type == X86_OP_IMM
            and jump.operands[0].imm in weak
            and load.mnemonic == "mov"
            and load.operands[0].type == X86_OP_REG
            and load.operands[0].reg == X86_REG_RSI
            and load.operands[1].type == X86_OP_MEM
            and load.operands[1].mem.base == X86_REG_RIP
        ):
            continue
        slot = load.address + load.size + load.disp
        pairs.append((vm.relative_slots.get(slot), jump.operands[0].imm))
    check(
        len(pairs) == 1 and pairs[0][0] == method,
        ("soldier subscription target", pairs),
    )
    caller = pairs[0][1]
    slow = rc_drop(vm, caller)
    check(
        slow == rc_drop(vm, constructor),
        "different Rc cleanup for the constructor and callback",
    )
    return caller, slow


def color_lookup(vm, remote, constructor, emit):
    """Identify the inlined ColorInfo arm by its getter, enqueue, insert and specific Rc cleanup."""
    getters = set(
        vm.sites(
            "gw2_rebuild::graphwar_module_container::GraphwarModuleContainer::get_module_wk"
        )
    )
    inserts = set(vm.sites("hashbrown::map::HashMap<K,V,S,A>::insert"))
    slow = rc_drop(vm, constructor)
    body = list(calls(vm, remote))
    hits = [
        (a[2], a[1], b[1])
        for a, b, c, d in zip(body, body[1:], body[2:], body[3:])
        if a[2] in getters and b[2] == emit and c[2] in inserts and d[2] == slow
    ]
    check(len(hits) == 1, ("color lookup and queue calls", hits))
    return hits[0]
