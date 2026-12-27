"""Seed the Linux AudioServer method lookup for synthetic Master bus probes."""

from struct import pack

from gdext_layout import linux_player_layout
from linux_oracle import _require as check
from player_machine import DI, DX, SI


def bind_master_index(vm, image, hook):
    """Keep the actual get_bus_index body, including its inlined form."""
    layout = linux_player_layout(vm, image)
    vm.wr(layout.binding + layout.live, b"\1")
    method = vm.alloc(8)
    if layout.mode == "eager":
        ptr = vm.alloc(0x2868)
        vm.wr(layout.eager_ptr_slot("server"), pack("<Q", ptr))
        vm.wr(ptr + 0x2860, pack("<Q", method))
        return layout, method

    # A lazy Server cell owns a RefCell. Simulate an occupied bucket only
    # after checking the guest's borrow and complete ClassMethodKey.
    table = layout.table("server")
    vm.wr(table, pack("<QQ", 1, 0))
    value = vm.alloc(8)
    vm.wr(value, pack("<Q", method))

    def hit(u):
        check(
            u.reg_read(SI) == table + 0x50 and vm.rq(table + 8) == (1 << 64) - 1,
            "Server cache borrow",
        )
        key = u.reg_read(DX)
        check(vm.rq(key + 8) == 11 and vm.rq(key + 24) == 13, "Master key lengths")
        check(vm.rd(vm.rq(key), 11) == b"AudioServer", "Master key class")
        check(vm.rd(vm.rq(key + 16), 13) == b"get_bus_index", "Master key method")
        check(vm.rq(key + 32) == 0x9282A87D, "Master method hash")
        vm.wr(u.reg_read(DI), pack("<QQ", 0, value + 8))
        return u.reg_read(DI)

    slots = {
        pc
        for pc, name in vm.symbols
        if "::lazy_keys::ClassMethodKey," in name and name.endswith(">::rustc_entry")
    }
    check(slots, "missing lazy ClassMethodKey lookup")
    for pc in slots:
        hook(pc, hit)
    return layout, method
