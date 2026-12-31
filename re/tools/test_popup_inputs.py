"""Exercise popup input decoding with synthetic x86-64 instructions."""

from unittest import TestCase

from campaign_dispatch import empty_level
from root_popup_commands import MASK, empty_lan


class Image:
    def __init__(self, method, code):
        self.code = bytes.fromhex(code)
        self.method = method
        self.symbols = [(0, "ctor"), (len(self.code), "end")]

    def rd(self, start, size):
        return self.code[start : start + size]

    def pick(self, name):
        if name != self.method:
            raise ValueError(name)
        return 0


class EmptyOption(TestCase):
    def test_level(self):
        def decode(code):
            return empty_level(Image("::CommandBusHost>::on_finish_play", code))

        root = "4889fb"  # mov rbx, rdi
        load = "49bf1100000000000080"  # movabs r15, 0x8000000000000011
        clear = "4c89bbb0000000"  # mov [rbx + 0xb0], r15
        direct = "48c783b0000000ffffffff"
        self.assertEqual(decode(root + load + clear), (1 << 63) + 17)
        self.assertEqual(decode(root + direct), MASK)
        bad = {
            "wrong root": "4889f3" + load + clear,
            "wrong source register": root + load + "4c89b3b0000000",
            "missing definition": root + clear,
            "clobber r15d": root + load + "4531ff" + clear,
            "clobber r15b": root + load + "41b700" + clear,
            "clobber ebx": root + load + "31db" + clear,
            "missing clear": root + load,
            "duplicate register clear": root + load + clear + clear,
            "duplicate immediate clear": root + direct + direct,
            "mixed clears": root + load + clear + direct,
        }
        for name, code in bad.items():
            with self.subTest(case=name), self.assertRaises(AssertionError):
                decode(code)

    def test_lan(self):
        def decode(code):
            return empty_lan(Image("::GraphwarBackend>::new", code))

        root = "4989ff"  # mov r15, rdi
        load = "48b81100000000000080"  # synthetic high value
        clear = "49898710010000"  # mov [r15 + 0x110], rax
        direct = "49c78710010000fcffffff"  # synthetic sign-extended value
        self.assertEqual(decode(root + load + clear), (1 << 63) + 17)
        self.assertEqual(decode(root + direct), MASK - 3)
        bad = {
            "wrong self": "4989f7" + load + clear,
            "wrong base": root + load + "49898610010000",
            "wrong offset": root + load + "49898718010000",
            "wrong size": root + load + "41898710010000",
            "indexed": root + load + "4989840f10010000",
            "missing self": load + clear,
            "missing load": root + clear,
            "wrong source": root + load + "49898f10010000",
            "wrong definition": root + "48b91100000000000080" + clear,
            "clobber al": root + load + "b000" + clear,
            "clobber eax": root + load + "31c0" + clear,
            "clobber r15d": root + "4531ff" + load + clear,
            "clobber r15w": root + "664531ff" + load + clear,
            "clobber r15b": root + "41b700" + direct,
            "missing clear": root + load,
            "duplicate register clear": root + load + clear + clear,
            "duplicate immediate clear": root + direct + direct,
            "mixed clears": root + load + clear + direct,
        }
        for name, code in bad.items():
            with self.subTest(case=name), self.assertRaises(AssertionError):
                decode(code)
